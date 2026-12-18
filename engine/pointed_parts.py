"""Parts the person points at, read from what is saved (design 6.25).
When the person's own words (a hand-in's note, an Ask's question) name a web link or a file by name, this reads the
saved input that holds it, if the request may read that input, and hands its words to the packet as outside evidence.
Nothing is fetched: no network call, no connector call. A part that can't be read is listed with the words the person
wrote and one reason, so the gap stays open and the person can paste it instead.

Rules, not the assistant, decide what is read, in this order:

1. Only the person's own words point. A link or a file name inside pasted or received text is never followed.
2. The inputs the request may read come first (its side, not forgotten, text still there). An input outside that is
   never matched, counted, ordered or named, and a reference to it is told exactly as one to something never saved.
3. A link is read from the newest saved input with the same address. A file name is read from the saved item it came
   with, as that file's block of the item's text. When more than one permitted file has the name and the request
   doesn't say which, none is read and the person is asked which file they mean; the file they pick is carried by its
   id and checked again against what the request may read when the work runs.
4. At most `steward.conversation.pointed_parts` parts are read; each part's text is cut at the limit a saved input's
   text already has (`steward.conversation.record_chars`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from html import escape
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from engine import provenance
from engine import sides as sides_module
from engine.ai.router import LEVELS
from engine.intake import source_text
from engine.local_day import day_text, zone_of
from engine.prompts import render
from engine.untrusted import outside_block, quoted_attribute

#: Why a part wasn't read. `unreadable` stands for everything outside what the request may read or not saved, and is
#: never told apart, so it never confirms that something protected exists.
UNREADABLE = "unreadable"
AMBIGUOUS = "ambiguous"
LIMIT = "limit"

_LINK = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>'\""
_FILE = re.compile(r"(?<![\w@/.\\-])[\w][\w()\-]*(?:\.[\w()\-]+)*\.[A-Za-z0-9]{1,8}(?![\w@])")
_BLOCK = re.compile(r"Attached file: (?P<name>[^\n]+)\n(?P<text>.*?)\nEnd of attached file: (?P=name)", re.DOTALL)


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
            "read": [{"source": r.source, **({"file": r.file, "name": r.name} if r.file else {})} for r in self.read],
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
    """An address as compared: lowercase scheme and host, no fragment, no trailing slash."""
    parts = urlsplit(link.strip())
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def references(words: str) -> list[tuple[str, str]]:
    """The links and file-name-like words in the person's words, in order of appearance, each as (kind, as written):
    kind is `link` or `name`. A word inside a link isn't a file name."""
    found: list[tuple[int, str, str]] = []
    rest = list(words)
    for match in _LINK.finditer(words):
        text = match.group(0).rstrip(_TRAILING)
        found.append((match.start(), "link", text))
        for i in range(match.start(), match.end()):
            rest[i] = " "
    for match in _FILE.finditer("".join(rest)):
        found.append((match.start(), "name", match.group(0)))
    found.sort()
    seen: set[tuple[str, str]] = set()
    ordered: list[tuple[str, str]] = []
    for _, kind, text in found:
        key = (kind, normalize_link(text) if kind == "link" else text.casefold())
        if key not in seen:
            seen.add(key)
            ordered.append((kind, text))
    return ordered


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
        if not self._on_allowed_side(sides) or not self.text_of(source_id).strip():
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
        name = " ".join(str(record.data["name"]).split())
        found = []
        for source in self.view.list("source"):
            if self.source(source.id) is None:
                continue
            for block in _BLOCK.finditer(self.text_of(source.id)):
                if block.group("name") == name and block.group("text").strip() == wanted:
                    found.append((source, block.group("text")))
                    break
        found.sort(key=lambda pair: str(pair[0].data["received_at"]), reverse=True)
        return found

    def _words_of_file(self, record: Any) -> str | None:
        from engine.extract import Unsupported, read_file
        from engine.extract.core import ExtractError
        from engine.files import read_bytes
        from engine.storage import StoreError

        limits = self.cfg.storage.files
        try:
            _, data = read_bytes(self.store, record.id)
            read = read_file(
                data,
                record.data["name"],
                record.data["media_type"],
                max_chars=limits.read_max_chars,
                max_bytes=int(limits.read_max_mb * 1024 * 1024),
                plugin=self.store.plugins.read_with_plugins,
            )
        except (StoreError, ExtractError, Unsupported, OSError, ValueError):
            return None
        return read.text.strip()


def _top(levels: list[str]) -> str:
    return max(levels, key=lambda level: LEVELS.index(level) if level in LEVELS else len(LEVELS))


def _cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars].rstrip() + "\n(cut: the rest isn't shown)"


def _part(ctx: _Context, source: Any, text: str, *, file: Any | None = None) -> Read:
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
        name=file.data["name"] if file is not None else None,
        trusted=source.data.get("trust") == "trusted",
    )


def _identified(ctx: _Context, words: str, candidates: list[tuple[Any, list[tuple[Any, str]]]]) -> Any | None:
    """The one of several permitted same-named files the request identifies, or None. It is the file of the saved
    item the request is about, or the one whose sender, or whose item's link, the person's words also name."""
    named = {
        v
        for v in (
            (ctx.request.get("about") or {}).get("id") or (ctx.request.get("about") or {}).get("record"),
            ctx.request.get("source"),
        )
        if v
    }
    from engine.names import People

    people = People(ctx.store, ctx.cfg)
    lowered = words.casefold()
    links = {normalize_link(m.group(0).rstrip(_TRAILING)) for m in _LINK.finditer(words)}
    chosen = []
    for record, carriers in candidates:
        ids = {source.id for source, _ in carriers}
        sender = record.data.get("from_person")
        sender_name = people.name(sender).casefold() if sender else ""
        by_item = bool(named & ids)
        by_words = bool(sender_name and sender_name in lowered) or any(
            source.data.get("url") and normalize_link(source.data["url"]) in links for source, _ in carriers
        )
        if by_item or by_words:
            chosen.append(record)
    return chosen[0] if len(chosen) == 1 else None


def resolve(
    ws: Any,
    store: Any,
    cfg: Any,
    request: Mapping[str, Any],
    words: str,
    picked: list[Mapping[str, Any]] | None = None,
) -> Resolved:
    """What the person's own `words` point at, read or not, for `request` (its data, as stored or about to be).
    `picked` are files the person chose after being asked which one they meant, each as {words, file}: the id is read,
    never the name, and is checked again against what the request may read now."""
    found = references(words)
    result = Resolved()
    if not found:
        return result
    ctx = _Context(ws, store, cfg, request)
    chosen = {str(p["words"]).casefold(): str(p["file"]) for p in picked or [] if p.get("words") and p.get("file")}
    maximum = cfg.steward.conversation.pointed_parts
    named: dict[str, list[Any]] = {}

    def permitted_files(name: str) -> list[Any]:
        key = name.casefold()
        if key not in named:
            named[key] = [
                record
                for record in ctx.view.list("file")
                if str(record.data.get("name") or "").casefold() == key and ctx.file(record.id) is not None
            ]
        return named[key]

    seen_sources: set[tuple[str, str | None]] = set()
    for kind, text in found:
        picked_id = chosen.get(text.casefold()) if kind == "name" else None
        if kind == "name" and picked_id is None and not permitted_files(text):
            continue  # a word that only looks like a file name: not a reference to anything the request may read
        if len(result.read) >= maximum:
            result.unread.append(Unread(text, LIMIT, limit=maximum))
            continue
        if kind == "link":
            target = normalize_link(text)
            holders = [
                s
                for s in ctx.view.list("source")
                if s.data.get("url") and normalize_link(s.data["url"]) == target and ctx.source(s.id) is not None
            ]
            holders.sort(key=lambda s: str(s.data["received_at"]), reverse=True)
            if not holders:
                result.unread.append(Unread(text, UNREADABLE))
                continue
            newest = holders[0]
            key = (newest.id, None)
            if key not in seen_sources:
                seen_sources.add(key)
                result.read.append(_part(ctx, newest, ctx.text_of(newest.id)))
            continue
        if picked_id is not None:
            record = ctx.file(picked_id)
            carriers = ctx.carriers(record) if record is not None else []
            if record is None or not carriers:
                result.unread.append(Unread(text, UNREADABLE))
                continue
            candidates = [(record, carriers)]
        else:
            candidates = [(r, ctx.carriers(r)) for r in permitted_files(text)]
            if len(candidates) > 1:
                one = _identified(ctx, words, candidates)
                if one is None:
                    result.unread.append(
                        Unread(
                            text,
                            AMBIGUOUS,
                            choices=tuple((r.id, carriers[0][0].id if carriers else "") for r, carriers in candidates),
                        )
                    )
                    continue
                candidates = [next(c for c in candidates if c[0].id == one.id)]
        record, carriers = candidates[0]
        if not carriers:
            result.unread.append(Unread(text, UNREADABLE))
            continue
        source, block = carriers[0]
        key = (source.id, record.id)
        if key not in seen_sources:
            seen_sources.add(key)
            result.read.append(_part(ctx, source, block, file=record))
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
            sender = record.data.get("from_person") if record is not None else None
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
