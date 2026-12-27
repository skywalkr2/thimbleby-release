"""The part of a watched item that is read when the whole is past the largest input (design 6.6).

What matters most is kept, in this order: the header lines, the newest message, the attached files, then the older
messages the text quotes. The newest message is what `engine/reply_split.py` reads as the writer's own text by plain
structure (quote marks, "On ... wrote:" lines, header blocks, forwarded messages), wherever it stands: above the
history, under it or between its paragraphs. Whatever is too long for its room keeps its start and its end, which is
also what happens to a text with no such structure, and a line says how much was left out between them. Every attached
file is named, read or not. Text is only taken out, never changed, so a quote from what is shown is still found in the
saved original."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from engine.cleaning import QUOTED_MARK
from engine.reply_lines import header_lines
from engine.reply_split import handed_in, line_groups

#: A text over the limit by no more than this share of it is read whole: a cut would cost more than it saves.
MARGIN = 100
#: Room kept for the line that says text was left out, with the breaks round it, and the least that line needs.
_MARK_ROOM = 60
_MARK_LEAST = 50
#: The least room worth giving a part of a file; with less, the file is only named.
_FILE_LEAST = 400
#: The most files named one by one, and the most characters of a file's name.
_FILES_NAMED = 50
_NAME_CHARS = 200
_FILE_STARTS = "Attached file: "
_FILE_ENDS = "End of attached file: "
_QUOTED_LINE = re.compile(rf"^{re.escape(QUOTED_MARK.rstrip())} ?", re.MULTILINE)


@dataclass(frozen=True)
class Part:
    """What is read of a text: `text` as the assistant is shown it, how many of its characters that is (`read`, of
    `of`), and what was missed: some of the `older` messages it quotes, the `middle` of its own text, and the `files`
    (their names) not read in full."""

    text: str
    read: int
    of: int
    older: bool = False
    middle: bool = False
    files: tuple[str, ...] = ()


@dataclass
class _Cut:
    """Texts being cut to their room, and how many of their characters were left out."""

    missed: int = 0

    def out(self, count: int) -> str:
        """The line that stands where `count` characters were left out."""
        self.missed += count
        return f"({count:,} characters were left out here)"

    def ends(self, text: str, room: int) -> str:
        """A text in at most `room` characters: whole, or its start and its end with the line between them."""
        if len(text) <= room:
            return text
        half = (room - _MARK_ROOM) // 2
        if half < _MARK_ROOM:
            return self.out(len(text)) if room >= _MARK_LEAST else self._nothing(text)
        start = _whole_lines(text[:half], from_end=False)
        end = _whole_lines(text[-half:], from_end=True)
        return f"{start}\n{self.out(len(text) - len(start) - len(end))}\n{end}"

    def _nothing(self, text: str) -> str:
        self.missed += len(text)
        return ""


def _whole_lines(text: str, *, from_end: bool) -> str:
    """A text's start (or its end), cut back at a line break in the half that may go, or else at a space, so no line
    or word is cut through where that can be helped."""
    for mark in ("\n", " "):
        at = text.find(mark) if from_end else text.rfind(mark)
        if from_end and 0 <= at < len(text) // 2:
            return text[at + 1 :]
        if not from_end and at > len(text) // 2:
            return text[:at]
    return text


def _shares(sizes: Sequence[int], room: int) -> list[int]:
    """How much of `room` each of several texts gets: the short ones whole, the long ones an equal share of the rest."""
    given = [0] * len(sizes)
    left = len(sizes)
    for at in sorted(range(len(sizes)), key=lambda n: sizes[n]):
        given[at] = min(sizes[at], max(room, 0) // left)
        room -= given[at]
        left -= 1
    return given


def _head(text: str) -> int:
    """Where the message itself starts: after the watcher's own line and the header lines, or 0 when there are none."""
    inner = handed_in(text).lstrip("\n")
    lines = inner.splitlines(keepends=True)
    head = header_lines(text)
    return len(text) - len(inner) + sum(map(len, lines[:head])) if 0 < head < len(lines) else 0


def _files(text: str) -> tuple[str, list[tuple[str, str]]]:
    """A text without its attached files' blocks, and each file's name and words."""
    lines = text.split("\n")
    ends: dict[str, list[int]] = {}
    for at, line in enumerate(lines):
        if line.startswith(_FILE_ENDS):
            ends.setdefault(line[len(_FILE_ENDS) :], []).append(at)
    body: list[str] = []
    files: list[tuple[str, str]] = []
    at = 0
    while at < len(lines):
        name = lines[at][len(_FILE_STARTS) :] if lines[at].startswith(_FILE_STARTS) else ""
        after = ends.get(name, [])
        place = bisect_right(after, at)
        if name and place < len(after):
            files.append((name, "\n".join(lines[at + 1 : after[place]])))
            at = after[place] + 1
            continue
        body.append(lines[at])
        at += 1
    return "\n".join(body).rstrip("\n"), files


def _runs(body: str) -> list[tuple[bool, str]]:
    """The body as runs of text, each with whether it is quoted history. A blank line belongs to the run before it."""
    lines, groups, _ = line_groups(_QUOTED_LINE.sub("> ", body))
    runs: list[tuple[bool, list[str]]] = []
    for line, shown, group in zip(lines, body.splitlines(keepends=True), groups, strict=True):
        quoted = group == "quoted"
        if runs and (runs[-1][0] == quoted or not line.strip()):
            runs[-1][1].append(shown)
        else:
            runs.append((quoted, [shown]))
    return [(quoted, "".join(text)) for quoted, text in runs]


def _quoted_run(cut: _Cut, text: str, given: int) -> str:
    """A run of quoted history in the room every run has and what it was `given` beside that."""
    room = min(len(text) + 2, _MARK_ROOM) + given - 2
    return text if len(text) <= room else cut.ends(text, room).rstrip("\n") + "\n\n"


def _named(name: str, words: str) -> str:
    return f"{_FILE_STARTS}{name}\n{words}\n{_FILE_ENDS}{name}"


def _short(name: str) -> str:
    return name[:_NAME_CHARS]


def part_of(text: str, chars: int) -> Part:
    """The part of `text` that is read when one call takes `chars` characters; the whole of it when it fits, or is over
    by next to nothing (`MARGIN`)."""
    if len(text) <= chars + chars // MARGIN:
        return Part(text, len(text), len(text))
    cut = _Cut()
    at = _head(text)
    head = cut.ends(text[:at], chars // 4)
    body, files = _files(text[at:])
    named, unnamed = files[:_FILES_NAMED], files[_FILES_NAMED:]
    # Every file's name has its place first; then the newest message, the files' words, and the older messages.
    names = [f"{_FILE_STARTS}{_short(name)} ({len(words):,} characters, not read)" for name, words in named]
    if unnamed:
        names.append(f"({len(unnamed):,} more attached files aren't named here and weren't read)")
        cut.missed += sum(len(words) for _, words in unnamed)
    room = chars - len(head) - sum(len(n) + 2 for n in names) - 2
    runs = _runs(body)
    own = sum(len(t) for quoted, t in runs if not quoted and t.strip())
    old = [t for quoted, t in runs if quoted]
    sizes = [len(t) + 2 for t in old]  # with the breaks that keep a cut one apart from what follows it
    least = sum(min(size, _MARK_ROOM) for size in sizes)
    fits = own > 0 and own + least <= room
    spare = room - own - least if fits else room - len(body)
    shown, missed_files = _with_files(cut, named, names, max(spare, 0))
    if unnamed:
        missed_files += tuple(_short(name) for name, _ in unnamed)
    room -= sum(len(s) for s in shown) - sum(len(n) for n in names)
    before = cut.missed
    if fits:
        given = iter(_shares([max(size - _MARK_ROOM, 0) for size in sizes], room - own - least))
        said = "".join(_quoted_run(cut, t, next(given)) if quoted else t for quoted, t in runs)
        older, middle = cut.missed > before, False
    elif own and old:
        # Its own text is longer than there is room for, or stands between too many quoted runs to say each: all the
        # room is its own, and the older messages are left out at once.
        mark = cut.out(sum(len(t) for t in old))
        mine = "".join(t for quoted, t in runs if not quoted)
        before = cut.missed
        said = f"{cut.ends(mine, room - len(mark) - 2)}\n{mark}"
        older, middle = True, cut.missed > before
    else:
        said = cut.ends(body, room)
        older, middle = False, cut.missed > before
    whole = "\n\n".join(p for p in (f"{head}{said}".rstrip("\n"), *shown) if p)
    return Part(whole, min(len(text) - cut.missed, len(whole)), len(text), older, middle, missed_files)


def _with_files(
    cut: _Cut, files: list[tuple[str, str]], names: list[str], room: int
) -> tuple[list[str], tuple[str, ...]]:
    """Each file as it is shown: its words, its start and end, or its name alone; and the names of those not read in
    full. `names` are the lines for a file that isn't read, whose room is already kept."""
    given = _shares([max(len(_named(n, w)) - len(names[at]), 0) for at, (n, w) in enumerate(files)], room)
    shown, missed = [], []
    for at, (name, words) in enumerate(files):
        whole = _named(name, words)
        may = len(names[at]) + given[at]
        frame = len(whole) - len(words)
        if len(whole) <= may:
            shown.append(whole)
            continue
        missed.append(_short(name))
        if may - frame < _FILE_LEAST:
            cut.missed += len(words)
            shown.append(names[at])
        else:
            shown.append(_named(name, cut.ends(words, may - frame)))
    return [*shown, *names[len(files) :]], tuple(missed)


def missed(part: Part) -> str:
    """What the assistant is told wasn't read, in words."""
    said = []
    if part.older:
        said.append("some of the earlier messages it quotes")
    if part.middle:
        said.append("the middle of its text")
    if part.files:
        said.append("all or part of the attached files named below as not read or with text left out")
    return "; ".join(said)
