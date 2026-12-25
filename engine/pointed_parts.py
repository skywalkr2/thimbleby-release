"""Parts the person points at, read from what is saved (design 6.25).
When the person's own words (a hand-in's note, an Ask's question) name a web link or a file by name, this reads the
saved input that holds it, if the request may read that input, and hands its words to the packet as outside evidence.
Nothing is fetched: no network call, no connector call. A part that can't be read is listed with the words the person
wrote and one reason, so the gap stays open and the person can paste it instead.

Rules, not the assistant, decide what is read, in this order:

1. Only the person's own words point. A link or a file name inside pasted or received text is never followed.
2. The inputs the request may read come first (its side, not forgotten, text still there). An input outside that is
   never matched, counted, ordered or named, and a reference to it is told exactly as one to something never saved.
3. A link is read from the newest saved input with the same address. The names of the files the request may read, kept
   files and documents handed in alike, are looked for in the words, longest first and as whole words, so a name with
   spaces is found. The file is read from the saved item it came with, as its block of the item's text. One that is
   named and can't be read is said so; a word that is no such file's name is not a reference. When more than one
   permitted file has the name and the request doesn't say which, none is read and the person is asked which file they
   mean; the file they pick is carried by its id and checked again against what the request may read when the work
   runs. A file that came with the words themselves is what the work is about already, so its name points at nothing
   else.
4. At most `steward.conversation.pointed_parts` parts are read; each part's text is cut at the limit a saved input's
   text already has (`steward.conversation.record_chars`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from html import escape
from typing import Any
from urllib.parse import urlunsplit

from engine import provenance
from engine import sides as sides_module
from engine.ai.router import LEVELS
from engine.intake import source_text
from engine.local_day import day_text, zone_of
from engine.prompts import render
from engine.untrusted import outside_block, quoted_attribute
from engine.web_address import parts_of

#: Why a part wasn't read. `unreadable` stands for everything outside what the request may read or not saved, and is
#: never told apart, so it never confirms that something protected exists.
UNREADABLE = "unreadable"
AMBIGUOUS = "ambiguous"
LIMIT = "limit"

_LINK = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>'\""
#: The ending every file's name has, without which it is only words.
_ENDING = re.compile(r"[^\s.]\.[A-Za-z0-9]{1,8}(?!\w)")
_BLOCK = re.compile(
    r"Attached (?P<what>file|picture): (?P<name>[^\n]+)\n(?P<text>.*?)\nEnd of attached (?P=what): (?P=name)", re.DOTALL
)
#: The line that stands where a file that couldn't be read would.
_GAP = re.compile(r"(?m)^Attached (?:file|picture): (?P<name>.+?) \(not read: .*\)")
_QUOTES = {ord(c): "'" for c in "\u2018\u2019\u201b\u02bc"} | {ord(c): '"' for c in "\u201c\u201d"}
#: The names of the files in each saved text, by its content's hash, which never changes.
_NAMES: dict[str, frozenset[str]] = {}
_NAMES_KEPT = 20_000


@dataclass(frozen=True)
class Read:
    source: str
    title: str
    kind: str
    received: str
    text: str
    level: str
    file: str | None = None
    name: str | None = None
    trusted: bool = False  # the saved input is the person's own, not outside content


@dataclass(frozen=True)
class Unread:
    words: str
    reason: str
    limit: int | None = None
    #: For `ambiguous`: the permitted files that match, each as (file id, saved item id).
    choices: tuple[tuple[str, str], ...] = ()


@dataclass
class Resolved:
    read: list[Read] = field(default_factory=list)
    unread: list[Unread] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.read or self.unread)

    @property
    def untrusted(self) -> bool:
        """Whether any part read is outside content, so the run that carries it is marked untrusted."""
        return any(not r.trusted for r in self.read)

    def level(self) -> str | None:
        return _top([r.level for r in self.read]) if self.read else None

    def texts(self) -> tuple[tuple[str, str], ...]:
        """Each read part's saved input id and words, for the evidence an answer may quote."""
        return tuple((r.source, r.text) for r in self.read)

    def as_record(self) -> dict[str, Any]:
        """What the request keeps: the parts read (the saved input, and the file for a file part) and the references
        that weren't read, as the person wrote them with their reason."""
        return {
            "read": [
                {"source": r.source, **({"file": r.file} if r.file else {}), **({"name": r.name} if r.name else {})}
                for r in self.read
            ],
            "unread": [
                {
                    "words": u.words,
                    "reason": u.reason,
                    **({"limit": u.limit} if u.limit is not None else {}),
                    **({"choices": [{"file": f, "source": s} for f, s in u.choices]} if u.choices else {}),
                }
                for u in self.unread
            ],
        }


def normalize_link(link: str) -> str:
    """An address as compared: lowercase scheme and host, no fragment, no trailing slash. One that can't be read is
    compared as it is written."""
    parts = parts_of(link)
    if parts is None:
        return link.strip()
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _plain(text: str) -> str:
    """A name or the person's words as they are compared: one form for each letter and each quotation mark."""
    return unicodedata.normalize("NFC", text).translate(_QUOTES)


def _key(name: str) -> str:
    return " ".join(_plain(name).split()).casefold()


def _links(words: str) -> tuple[list[tuple[int, str]], str]:
    """The web links in the words, each with its place, and the words with those left blank."""
    found, rest = [], list(words)
    for match in _LINK.finditer(words):
        found.append((match.start(), match.group(0).rstrip(_TRAILING)))
        rest[match.start() : match.end()] = " " * len(match.group(0))
    return found, "".join(rest)


def _names_in(words: str, names: Iterable[str]) -> list[tuple[int, str]]:
    """The names that stand in the words as whole words, each with its place and as the person wrote it. The longest
    comes first, so a name inside a longer one that is there isn't found as well."""
    found: list[tuple[int, str]] = []
    # Folding can make two letters of one, so each folded letter remembers the one the person typed.
    folded, typed = "", []
    for at, letter in enumerate(words):
        folded += letter.casefold()
        typed += [at] * (len(folded) - len(typed))
    lowered = " ".join(folded.split())
    for name in sorted({_key(n) for n in names if _ENDING.search(n)}, key=lambda n: (-len(n), n)):
        if name not in lowered:
            continue
        parts = r"\s+".join(re.escape(part) for part in name.split())
        for match in re.finditer(rf"(?<![\w@/.\\-]){parts}(?![\w@-]|\.\w)", folded):
            start, end = match.span()
            found.append((typed[start], " ".join(words[typed[start] : typed[end - 1] + 1].split())))
            folded = folded[:start] + " " * (end - start) + folded[end:]
    return found


def files_of(text: str) -> frozenset[str]:
    """The names, as compared, of the files a saved text holds or says it couldn't read."""
    return frozenset(_key(m.group("name")) for pattern in (_BLOCK, _GAP) for m in pattern.finditer(text))


@dataclass(frozen=True)
class _File:
    """A file the request may read: its id (the kept file's, or the saved item's for one with no record of its own),
    and the saved items it can be read from with its words, newest first; none when it can't be read."""

    id: str
    record: Any | None
    carriers: list[tuple[Any, str]]


class _Context:
    """What one request may read, and the saved inputs it names, worked out once."""

    def __init__(self, ws: Any, store: Any, cfg: Any, request: Mapping[str, Any]) -> None:
        self.ws, self.store, self.cfg, self.request = ws, store, cfg, request
        self.view = store.read()
        self.allowed = provenance.search_sides(store, cfg, request)
        self._text: dict[str, str] = {}
        self._carriers: dict[str, list[tuple[Any, str]]] = {}

    def _on_allowed_side(self, sides: frozenset[str] | None) -> bool:
        if self.allowed is None:
            return True
        if sides is None:
            return not self.allowed  # work on no side that could be told reads only what sits on no side
        return bool(sides) and sides <= self.allowed

    def text_of(self, source_id: str) -> str:
        if source_id not in self._text:
            self._text[source_id] = source_text(self.ws, self.store, source_id)
        return self._text[source_id]

    def source(self, source_id: str) -> Any | None:
        """The saved input when the request may read it: on a side it may read, not forgotten, its text still there."""
        record = self.view.get("source", source_id)
        if record is None:
            return None
        sides = provenance.sides_of_source(self.view, self.cfg, source_id)
        # What came with the message itself, saved on no side (its conversation is on several), is the message's own.
        own = sides is None and source_id in (self.request.get("attached") or [])
        if not (own or self._on_allowed_side(sides)) or not self.text_of(source_id).strip():
            return None
        return record

    def file(self, file_id: str) -> Any | None:
        """The kept file when the request may read it: on a side it may read and not forgotten."""
        record = self.view.get("file", file_id)
        if record is None or not record.data.get("name") or not record.data.get("sha256"):
            return None
        project = record.data.get("project")
        if project:
            side = sides_module.side_of_project(self.view, self.cfg, project)
            return record if self._on_allowed_side(frozenset([side]) if side else None) else None
        carriers = self.carriers(record)
        if carriers:
            return record
        # A kept file with no saved item to read it from: placed by nothing, so only unplaced work may name it.
        return record if self._on_allowed_side(None) else None

    def names_in(self, source: Any) -> frozenset[str]:
        """The names of the files a saved input holds, whoever may read it (`source` decides that)."""
        digest = str(source.data.get("content_hash") or source.id)
        if digest not in _NAMES:
            if len(_NAMES) >= _NAMES_KEPT:
                _NAMES.clear()
            _NAMES[digest] = files_of(self.text_of(source.id))
        return _NAMES[digest]

    def file_names(self) -> set[str]:
        """The name of every saved file, as compared. Only `called` says which the request may read, so a name that
        belongs to none of those is left out before anything is told of it."""
        kept = {_key(str(f.data.get("name") or "")) for f in self.view.list("file")}
        return kept.union(*(self.names_in(s) for s in self.view.list("source"))) - {""}

    def own_names(self) -> set[str]:
        """The names of the files that came with the request itself: they are in front of the work already."""
        sources = [self.request.get("source"), *(self.request.get("attached") or [])]
        held = [s for i in sources if i and (s := self.view.get("source", i)) is not None]
        parts = [*(self.request.get("parts") or []), *(self.request.get("not_attached") or [])]
        return {_key(p["name"]) for p in parts if p.get("name")}.union(*(self.names_in(s) for s in held))

    def called(self, name: str) -> list[_File]:
        """The files of this name the request may read: the kept ones, and those that are only words of a saved item,
        the same words counted once. A file that can't be read is among them only when no other has the name."""
        key = _key(name)
        kept = [
            _File(r.id, r, self.carriers(r))
            for r in self.view.list("file")
            if _key(str(r.data.get("name") or "")) == key and self.file(r.id) is not None
        ]
        have = {(source.id, text.strip()) for f in kept for source, text in f.carriers}
        words = {text.strip() for f in kept for _, text in f.carriers}
        holders = [s for s in self.view.list("source") if key in self.names_in(s) and self.source(s.id) is not None]
        holders.sort(key=lambda s: str(s.data["received_at"]), reverse=True)
        handed: list[_File] = []
        for source in holders:
            for block in _BLOCK.finditer(self.text_of(source.id)):
                text = block.group("text")
                if _key(block.group("name")) != key or (source.id, text.strip()) in have or text.strip() in words:
                    continue
                words.add(text.strip())
                handed.append(_File(source.id, None, [(source, text)]))
        readable = [f for f in kept if f.carriers] + handed
        return readable or kept or [_File(s.id, None, []) for s in holders[:1]]

    def carriers(self, record: Any) -> list[tuple[Any, str]]:
        if record.id not in self._carriers:
            self._carriers[record.id] = self._find_carriers(record)
        return self._carriers[record.id]

    def _find_carriers(self, record: Any) -> list[tuple[Any, str]]:
        """The permitted saved inputs a kept file came with, newest first, each with that file's words in it: the
        block of the item's text that is the file read as text."""
        wanted = self._words_of_file(record)
        if wanted is None:
            return []
        name = _key(str(record.data["name"]))
        found = []
        for source in self.view.list("source"):
            if name not in self.names_in(source) or self.source(source.id) is None:
                continue
            for block in _BLOCK.finditer(self.text_of(source.id)):
                if _key(block.group("name")) == name and block.group("text").strip() == wanted:
                    found.append((source, block.group("text")))
                    break
        found.sort(key=lambda pair: str(pair[0].data["received_at"]), reverse=True)
        return found

    def _words_of_file(self, record: Any) -> str | None:
        from engine.extract import Unsupported, bounds_of
        from engine.extract.bounded import read_bounded
        from engine.extract.core import ExtractError
        from engine.files import read_bytes
        from engine.storage import StoreError

        limits = self.cfg.storage.files
        try:
            _, data = read_bytes(self.store, record.id)
            read = read_bounded(
                data,
                record.data["name"],
                record.data["media_type"],
                max_chars=limits.read_max_chars,
                max_bytes=int(limits.read_max_mb * 1024 * 1024),
                seconds=limits.read_seconds,
                memory_mb=limits.read_memory_mb,
                plugin=self.store.plugins.read_with_plugins,
                bounds=bounds_of(limits),
            )
        except (StoreError, ExtractError, Unsupported, OSError, ValueError):
            return None
        return read.text.strip()


def _top(levels: list[str]) -> str:
    return max(levels, key=lambda level: LEVELS.index(level) if level in LEVELS else len(LEVELS))


def _cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars].rstrip() + "\n(cut: the rest isn't shown)"


def _part(ctx: _Context, source: Any, text: str, *, file: Any | None = None, name: str | None = None) -> Read:
    level = provenance.level_of_record(
        ctx.store, ctx.cfg, "source", source, provenance.sides_of_source(ctx.view, ctx.cfg, source.id)
    )
    if file is not None:
        level = _top([level, str(file.data.get("sensitivity") or "open")])
    return Read(
        source=source.id,
        title=str(source.data.get("title") or source.id),
        kind=str(source.data.get("kind") or ""),
        received=day_text(source.data["received_at"], zone_of(ctx.cfg)),
        text=_cut(text.strip(), ctx.cfg.steward.conversation.record_chars),
        level=level,
        file=file.id if file is not None else None,
        name=file.data["name"] if file is not None else name,
        trusted=source.data.get("trust") == "trusted",
    )


def _identified(ctx: _Context, words: str, candidates: list[_File]) -> _File | None:
    """The one of several permitted same-named files the request identifies, or None. It is the file of the saved
    item the request is about, or the one whose sender, or whose item's link, the person's words also name."""
    about = ctx.request.get("about") or {}
    from engine.names import People

    people = People(ctx.store, ctx.cfg)
    lowered = words.casefold()
    links = {normalize_link(link) for _, link in _links(words)[0]}
    chosen = []
    for each in candidates:
        ids = {source.id for source, _ in each.carriers}
        sender = _sender(each)
        sender_name = people.name(sender).casefold() if sender else ""
        by_item = bool({about.get("id"), about.get("record")} & ids)
        by_words = bool(sender_name and sender_name in lowered) or any(
            source.data.get("url") and normalize_link(source.data["url"]) in links for source, _ in each.carriers
        )
        if by_item or by_words:
            chosen.append(each)
    return chosen[0] if len(chosen) == 1 else None


def _sender(each: _File) -> str | None:
    """The id of the person a file came from, when its record or its saved item says."""
    if each.record is not None:
        return each.record.data.get("from_person")
    return each.carriers[0][0].data.get("from_person") if each.carriers else None


def resolve(
    ws: Any,
    store: Any,
    cfg: Any,
    request: Mapping[str, Any],
    words: str,
    picked: list[Mapping[str, Any]] | None = None,
    beside: Iterable[str] = (),
) -> Resolved:
    """What the person's own `words` point at, read or not, for `request` (its data, as stored or about to be).
    `picked` are files the person chose after being asked which one they meant, each as {words, file}: the id is read,
    never the name, and is checked again against what the request may read now. `beside` names the files handed in with
    the words, when the request doesn't hold them yet."""
    words = _plain(words)
    links, rest = _links(words)
    result = Resolved()
    if not links and not _ENDING.search(rest):
        return result
    ctx = _Context(ws, store, cfg, request)
    chosen = {_key(str(p["words"])): str(p["file"]) for p in picked or [] if p.get("words") and p.get("file")}
    named: list[tuple[int, str]] = []
    if _ENDING.search(rest):
        own = ctx.own_names() | {_key(name) for name in beside}
        named = [(at, name) for at, name in _names_in(rest, ctx.file_names() | chosen.keys()) if _key(name) not in own]
    maximum = cfg.steward.conversation.pointed_parts
    seen: set[tuple[str, str]] = set()
    seen_sources: set[tuple[str, str | None]] = set()
    for _, kind, text in sorted([*((at, "link", x) for at, x in links), *((at, "name", x) for at, x in named)]):
        said = (kind, normalize_link(text) if kind == "link" else _key(text))
        if said in seen:
            continue
        seen.add(said)
        picked_id = chosen.get(said[1]) if kind == "name" else None
        candidates: list[_File] = []
        if kind == "name":
            candidates = ctx.called(text)
            if picked_id is None and not candidates:
                continue  # the name of nothing the request may read: not a reference, and nothing is told of it
        if len(result.read) >= maximum:
            result.unread.append(Unread(text, LIMIT, limit=maximum))
            continue
        if kind == "link":
            holders = [
                s
                for s in ctx.view.list("source")
                if s.data.get("url") and normalize_link(s.data["url"]) == said[1] and ctx.source(s.id) is not None
            ]
            holders.sort(key=lambda s: str(s.data["received_at"]), reverse=True)
            if not holders:
                result.unread.append(Unread(text, UNREADABLE))
                continue
            newest = holders[0]
            if (newest.id, None) not in seen_sources:
                seen_sources.add((newest.id, None))
                result.read.append(_part(ctx, newest, ctx.text_of(newest.id)))
            continue
        if picked_id is not None:
            candidates = [f for f in candidates if f.id == picked_id]
        elif len(candidates) > 1:
            one = _identified(ctx, words, candidates)
            if one is None:
                choices = tuple((f.id, f.carriers[0][0].id if f.carriers else "") for f in candidates)
                result.unread.append(Unread(text, AMBIGUOUS, choices=choices))
                continue
            candidates = [one]
        if not candidates or not candidates[0].carriers:
            result.unread.append(Unread(text, UNREADABLE))
            continue
        file = candidates[0]
        source, block = file.carriers[0]
        if (source.id, file.id) not in seen_sources:
            seen_sources.add((source.id, file.id))
            result.read.append(_part(ctx, source, block, file=file.record, name=text))
    return result


def carried(ws: Any, store: Any, cfg: Any, request: Mapping[str, Any], ids: Iterable[str]) -> Resolved:
    """The saved inputs a conversation carries from its first ask, read again for `request` (its data, as stored or
    about to be): each is read only when the request may read it now, on a side it may read, not forgotten and its
    text still there. One it may not read is left out without a word, so nothing from another side is named or
    counted. Within the same limit as the parts a person points at."""
    ctx = _Context(ws, store, cfg, request)
    result = Resolved()
    maximum = cfg.steward.conversation.pointed_parts
    for source_id in dict.fromkeys(ids):
        source = ctx.source(source_id)
        if source is None:
            continue
        if len(result.read) >= maximum:
            break
        result.read.append(_part(ctx, source, ctx.text_of(source_id)))
    return result


def packet_block(resolved: Resolved, root: Any) -> str:
    """The parts for the request part of a packet: each read part in its own outside block with its source, title, kind
    and received date, and a line naming each that wasn't read. Empty when nothing was pointed at."""
    if not resolved.any:
        return ""
    blocks = []
    for part in resolved.read:
        marks = (
            f' title="{quoted_attribute(part.title)}" kind="{escape(part.kind)}" received="{escape(part.received)}"'
            + (f' file="{quoted_attribute(part.name)}"' if part.name else "")
        )
        blocks.append(outside_block(part.text, part.source, marks=marks))
    lines = []
    for gap in resolved.unread:
        why = {
            UNREADABLE: "it couldn't be read here",
            AMBIGUOUS: "more than one file has this name",
            LIMIT: f"more than the limit of {gap.limit} parts",
        }[gap.reason]
        lines.append(f"- {outside_block(gap.words, 'words', inline=True)}: {why}")
    parts = render("pointed-parts", {"parts": "\n\n".join(blocks), "unread": ""}, root) if blocks else ""
    unread = render("pointed-parts-unread", {"lines": "\n".join(lines)}, root) if lines else ""
    return "\n\n".join(x for x in (parts.replace("\n\n\n", "\n\n").strip(), unread) if x)


def describe(store: Any, cfg: Any, request: Mapping[str, Any]) -> dict[str, Any] | None:
    """What a request kept about the parts its words pointed at, for the screen: each part read (its saved input and
    title, to open it) and each reference that wasn't, with the files to pick from when more than one had the name, each
    by its sender and received date. None for a request that pointed at nothing. Nothing outside what the request could
    read is ever in the record, so nothing here confirms that something protected exists."""
    kept = request.get("pointed")
    if not kept:
        return None
    from engine.names import People

    view = store.read()
    people = People(store, cfg)
    read = []
    for part in kept.get("read") or []:
        source = view.get("source", part["source"])
        read.append(
            {
                "source": part["source"],
                "title": str(source.data.get("title") or part["source"]) if source is not None else part["source"],
                "name": part.get("name"),
            }
        )
    unread = []
    for gap in kept.get("unread") or []:
        choices = []
        for choice in gap.get("choices") or []:
            record = view.get("file", choice["file"])
            item = view.get("source", choice["source"]) if choice.get("source") else None
            came = record or item  # a handed-in document with no file of its own is known by its saved item
            sender = came.data.get("from_person") if came is not None else None
            choices.append(
                {
                    "file": choice["file"],
                    "source": choice.get("source") or None,
                    "name": record.data["name"] if record is not None else gap["words"],
                    "sender": people.name(sender) if sender else None,
                    "received": day_text(item.data["received_at"], zone_of(cfg)) if item is not None else None,
                }
            )
        unread.append(
            {
                "words": gap["words"],
                "reason": gap["reason"],
                "limit": gap.get("limit"),
                "choices": choices,
            }
        )
    return {
        "read": read,
        "unread": unread,
        "side": request.get("side"),
        "project": request.get("project"),
    }
