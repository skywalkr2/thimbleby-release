"""Input cleaning before any AI call (design 6.6).

Quoted history that matches text already saved is removed; quoted text that doesn't match is kept and marked. A line
that starts a signature ends the message. Paragraphs matching a disclaimer pattern are removed. The result only ever
removes text (and adds markers), so a quote from the cleaned text is still found in the saved original.
"""

from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from engine.config.schema import CleaningSettings

QUOTED_MARK = "[quoted] "
_WROTE = re.compile(r"^\s*On .{3,200} wrote:\s*$")


@dataclass(frozen=True)
class Cleaned:
    text: str
    removed_quoted_lines: int
    marked_quoted_lines: int
    removed_signature: bool
    removed_paragraphs: int


def normalize(text: str) -> str:
    """Lowercase, straighten quotes and collapse whitespace, for comparing quotes with sources."""
    table = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
    return re.sub(r"\s+", " ", text.translate(table)).strip().lower()


class NormalizedFiles:
    """Saved text files as `normalize` makes them, kept between inputs so each file is read and normalized once, not for
    every input that quotes something. A file's entry holds only while its size and modified time are what they were
    when it was read, so a file that was rewritten or removed is never answered from memory. The memory held is bounded
    by the number of characters; the least recently used files go first."""

    def __init__(self, max_chars: int) -> None:
        self._max = max_chars
        self._held: OrderedDict[str, tuple[int, int, str]] = OrderedDict()
        self._chars = 0
        self._lock = threading.Lock()

    def text(self, path: Path) -> str:
        """The normalized text of a file, or an empty string when there is no such file."""
        try:
            info = os.stat(path)
        except OSError:
            return ""
        key = str(path)
        with self._lock:
            held = self._held.get(key)
            if held is not None and held[0] == info.st_size and held[1] == info.st_mtime_ns:
                self._held.move_to_end(key)
                return held[2]
        try:
            found = normalize(path.read_text(encoding="utf-8")) if info.st_size else ""
        except OSError:
            return ""
        with self._lock:
            before = self._held.pop(key, None)
            if before is not None:
                self._chars -= len(before[2])
            if len(found) <= self._max:
                self._held[key] = (info.st_size, info.st_mtime_ns, found)
                self._chars += len(found)
                while self._chars > self._max:
                    _, (_, _, dropped) = self._held.popitem(last=False)
                    self._chars -= len(dropped)
        return found


class _Known:
    """The saved texts a quote is compared with, read and normalized only as far as a comparison needs: none when the
    input quotes nothing, and no more than up to the first text that holds the quote."""

    def __init__(self, normalized: Iterable[str]) -> None:
        self._rest = iter(normalized)
        self._seen: list[str] = []

    def holds(self, body: str) -> bool:
        if any(body in k for k in self._seen):
            return True
        for k in self._rest:
            if not k:
                continue
            self._seen.append(k)
            if body in k:
                return True
        return False


def clean(
    text: str,
    settings: CleaningSettings,
    known_texts: Iterable[str] = (),
    known_normalized: Iterable[str] | None = None,
) -> Cleaned:
    """`known_texts` (or `known_normalized`, the same texts already as `normalize` makes them) may be a generator: it
    is read only as far as a quoted block needs."""
    known = _Known(
        known_normalized if known_normalized is not None else (normalize(t) for t in known_texts if t.strip())
    )
    lines = text.replace("\r\n", "\n").split("\n")

    kept: list[str] = []
    signature = False
    for line in lines:
        if any(line.startswith(marker) for marker in settings.signature_markers):
            signature = True
            break
        kept.append(line)

    out: list[str] = []
    removed_quoted = marked_quoted = 0
    i = 0
    while i < len(kept):
        line = kept[i]
        if line.lstrip().startswith(">") or _WROTE.match(line):
            block: list[str] = []
            while i < len(kept) and (kept[i].lstrip().startswith(">") or _WROTE.match(kept[i]) or not kept[i].strip()):
                block.append(kept[i])
                i += 1
            quoted = [b.lstrip()[1:].lstrip() if b.lstrip().startswith(">") else "" for b in block]
            body = normalize(" ".join(q for q in quoted if q))
            if settings.remove_quoted and body and known.holds(body):
                removed_quoted += len(block)
                continue
            for b in block:
                if b.lstrip().startswith(">"):
                    out.append(QUOTED_MARK + b.lstrip()[1:].lstrip())
                    marked_quoted += 1
                elif b.strip():
                    out.append(b)
            continue
        out.append(line)
        i += 1

    paragraphs = re.split(r"\n\s*\n", "\n".join(out))
    patterns = [re.compile(p) for p in settings.remove_patterns]
    kept_paragraphs = [p for p in paragraphs if not any(pat.match(p.strip()) for pat in patterns)]
    result = "\n\n".join(p.strip("\n") for p in kept_paragraphs if p.strip()).strip()
    return Cleaned(
        text=result,
        removed_quoted_lines=removed_quoted,
        marked_quoted_lines=marked_quoted,
        removed_signature=signature,
        removed_paragraphs=len(paragraphs) - len(kept_paragraphs),
    )


def quoted_messages(text: str) -> int:
    """How many earlier messages the cleaned input quotes: each run of quoted lines counts once, and inside a run each
    "On ... wrote:" or "From:" header marks another message, so a long reply chain counts every message in it."""
    runs, headers, inside = 0, 0, False
    for line in text.splitlines():
        quoted = line.startswith(QUOTED_MARK)
        if quoted and not inside:
            runs += 1
        if quoted:
            body = line[len(QUOTED_MARK) :].lstrip("> ").strip()
            if _WROTE.match(body) or body.startswith("From:"):
                headers += 1
        inside = quoted or (inside and not line.strip())
    return max(runs, headers)
