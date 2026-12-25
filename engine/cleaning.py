"""Input cleaning before any AI call (design 6.6).

Quoted history that matches text already saved is removed; quoted text that doesn't match is kept and marked. A
signature marker is dropped with the sender's name and the contact lines right under it (a title, a phone number, an
address, a link), never anything else that stands there (a request, a forwarded message, more text), and the text says
how many lines were left out (`signature_mark`). A marker on the first line is the message's own text. Paragraphs
matching a disclaimer pattern are removed. The result only ever removes text (and adds markers), so a quote
from the cleaned text is still found in the saved original.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from engine.config.schema import CleaningSettings

QUOTED_MARK = "[quoted] "
_WROTE = re.compile(r"^\s*On .{3,200} wrote:\s*$")


def one_line_ending(text: str) -> str:
    """The text with every line ended the same way, whichever computer it was written on. Words that are handed in go
    through this once, before anything is measured, hashed or saved, so what is read back is what was measured."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def signature_mark(count: int) -> str:
    """What the text says where the lines of a signature were taken out. The one place these words are spelled."""
    return f"(a signature of {count} line{'' if count == 1 else 's'} was left out)"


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


#: At most this many words after a worded signature marker on its line: a device's footer or a sign-off ("Sent from my
#: iPhone", "Sent from my mobile device, excuse typos."). A longer line is a sentence that only starts the same way.
_MARKER_WORDS = 5
#: At most this many lines under a marker read as the signature it starts (a name, a title, a number or two).
_SIGNATURE_LINES = 6
#: The longest line read as a contact line, and the most of a From line's value read for the sender's name.
_CONTACT_CHARS = 200
_SENDER_CHARS = 400

#: What stands between the parts of a contact line ("Operations | 555 0100 | dev@example.com").
_PARTS = re.compile(r"\s*[|\u2022\u00b7]\s*")
_ADDRESS = re.compile(r"<?[\w.+-]+@[\w-]+(?:\.[\w-]+)+>?")
_LINK = re.compile(r"\(?(?:https?://|www\.)\S+", re.IGNORECASE)
_PHONE = re.compile(
    r"(?<![\w@,.])\+?\(?\d[\d ()./-]*\d(?:\s*(?:ext\.?|extension|x)\s*\d{1,6})?(?![\w,])", re.IGNORECASE
)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}")
_PHONE_DIGITS = range(7, 16)
#: The words a contact line may hold beside an address, a link or a number: what kind of contact it is.
_LABEL_LIST = """
    tel telephone phone mobile mob cell fax office direct work home switchboard email e mail web website site
    t m p f w d o or and
"""
_LABELS = frozenset(_LABEL_LIST.split())
_LABELLED = re.compile(r"(?:job title|title|role|position|company|organi[sz]ation|employer)\s*:\s*(.+)", re.IGNORECASE)
#: The last word of a job title, a team or a company, or of its first part ("Head of Partnerships", "VP, Sales"). A
#: line of capitalized words with none of them is not known to be a title, so it is read.
_TITLE_LIST = """
    accountant administrator adviser advisor agent analyst architect assistant associate attorney buyer ceo cfo chair
    chairman chairwoman chief clerk consultant cofounder coo coordinator copywriter cto designer developer director
    editor engineer executive founder head illustrator intern lawyer lead leader lecturer manager nurse officer owner
    partner photographer planner president principal producer professor representative researcher secretary solicitor
    specialist supervisor teacher technician trainer translator treasurer vp
    accounting accounts administration admin communications department dept desk division engineering finance group hr
    legal logistics marketing office operations procurement purchasing sales services support team
    ag co company corp corporation gmbh inc limited llc llp ltd plc
"""
_TITLE_WORDS = frozenset(_TITLE_LIST.split())
_TITLE_BREAK = re.compile(r"\s+(?:of|for|and|&)\s+|\s*,\s*|\s+-\s+")
_CAPITALIZED = r"[^\W\d_a-z][^\W\d_]*(?:[.'\u2019-][^\W\d_]+)*\.?"
_TITLE = re.compile(rf"{_CAPITALIZED}(?:(?:\s*,)?\s+(?:(?:of|for|and|the|&|-)\s+)*{_CAPITALIZED}){{0,5}}")
_STREET = re.compile(
    r"\d{1,5}[A-Za-z]?,?\s+(?:[A-Z][\w'\u2019.-]*\s+){1,4}"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Square|Sq|Court|Ct|Boulevard|Blvd|Terrace|Crescent)\.?"
    r"(?:,?\s+[A-Z0-9][A-Za-z0-9-]*){0,5}"
)


def _titled(text: str) -> bool:
    """Whether a part of a line reads as a job title, a team or a company."""
    if len(text) > _CONTACT_CHARS or _TITLE.fullmatch(text) is None:
        return False
    return any(part.split()[-1].strip(".").casefold() in _TITLE_WORDS for part in _TITLE_BREAK.split(text) if part)


def _contact_line(line: str, sender: _Sender) -> bool:
    """Whether a line under a signature marker only says who the sender is or how to reach them: each of its parts is
    their name, a title, a street address, or an address, a link or a phone number with no words beside it but its
    label. When it can't be told, it is not one, and it is read."""
    text = line.strip()
    if not text or len(text) > _CONTACT_CHARS:
        return False
    return all(sender.is_named(part) or _contact_part(part) for part in _PARTS.split(text) if part)


def _contact_part(part: str) -> bool:
    labelled = _LABELLED.fullmatch(part)
    if labelled is not None:
        return _TITLE.fullmatch(labelled.group(1)) is not None
    if _titled(part) or _STREET.fullmatch(part) is not None:
        return True
    reached = False

    def take(found: re.Match[str]) -> str:
        nonlocal reached
        reached = True
        return " "

    def number(found: re.Match[str]) -> str:
        written = found.group()
        # A run of digits with nothing between them may be any number (an account's, a sum), so it is read.
        plain = written.isdigit() and not any(w in _LABELS for w in re.findall(r"[a-z]+", part.casefold()))
        if len(re.findall(r"\d", written)) not in _PHONE_DIGITS or plain or _DAY.fullmatch(written.strip()):
            return written
        return take(found)

    rest = _PHONE.sub(number, _LINK.sub(take, _ADDRESS.sub(take, part)))
    return reached and all(word in _LABELS for word in re.findall(r"\w+", rest.casefold()))


def _name_words(text: str) -> list[str]:
    """The words of a name in lower case with their accents taken off."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.findall(r"[^\W\d_]+", plain.casefold())


class _Sender:
    """Who a message is from, as the From line above its text writes them, for telling a signed name from an item of a
    list. A text that holds several messages has several From lines; the nearest one above a line is its sender's."""

    def __init__(self) -> None:
        self._written = ""
        self._words: set[str] | None = None

    def meet(self, line: str) -> None:
        from engine.reply_split import opens_from

        if opens_from(line):
            self._written, self._words = line.partition(":")[2][:_SENDER_CHARS], None

    def is_named(self, name: str) -> bool:
        """Whether a name is the sender's: each of its words is one of theirs (in their name, or in their address before
        the "@"), an initial standing for a word, or all of them run together are. Never when no From line was met."""
        if self._words is None:
            self._words = set(_name_words(re.sub(r"@[\w.-]+", " ", self._written)))
        own = self._words
        words = _name_words(name)
        if not own or not words:
            return False
        if "".join(words) in own:
            return True
        initials = {word[0] for word in own}
        return any(w in own and len(w) > 1 for w in words) and all(
            w in own or (len(w) == 1 and w in initials) for w in words
        )


def _marker_line(lines: list[str], at: int, markers: Iterable[str], history: _History, sender: _Sender) -> bool:
    """Whether the line at `at` is a signature marker. A marker with words in it ("Sent from my ") starts the line and
    is followed by no more than a footer's or a sign-off's words. A delimiter with none ("-- ") is the whole line, or is
    followed by the sender's own name with no line beside it starting the same way that ends the sender's own text
    (`_signs_off`), so a list or a sentence written with dashes is read, and so is any other name."""
    from engine.reply_split import name_like

    line = lines[at]
    for marker in markers:
        if not marker or not line.startswith(marker):
            continue
        rest = line[len(marker) :].strip()
        if any(c.isalpha() for c in marker):
            if len(rest.split()) <= _MARKER_WORDS:
                return True
            continue
        dash = marker.rstrip()
        beside = any(0 <= j < len(lines) and lines[j].startswith(dash) for j in (at - 1, at + 1))
        if not rest or (
            name_like(rest) and not beside and sender.is_named(rest) and _signs_off(lines, at, dash, history)
        ):
            return True
    return False


def _signs_off(lines: list[str], at: int, dash: str, history: _History) -> bool:
    """Whether a name after a dash delimiter at `at` signs the sender's own text off rather than being an item of a
    list: it stands in the last paragraph before any quoted or forwarded history, no later line of that text starts
    with the dashes, the line above it doesn't announce a list (ending in a colon), the line under it isn't indented,
    no earlier line of its paragraph starts with the dashes, and the paragraph before doesn't start with them. Each
    look stops at the first line that settles it, so many dashed lines are read in time in line with their number."""
    ends = history.after(at)
    gap = False
    for j in range(at + 1, ends):
        if lines[j].startswith(dash):
            return False  # a later dashed line: a list
        if not lines[j].strip():
            gap = True
        elif gap:
            return False  # another paragraph of the sender's text follows
    under = lines[at + 1] if at + 1 < ends else ""
    if under.strip() and under[:1].isspace():
        return False  # a head over indented items
    k = at - 1
    while k >= 0 and lines[k].strip():
        if lines[k].startswith(dash):
            return False  # an earlier dashed line in its paragraph: a list
        k -= 1
    above = at - 1
    while above >= 0 and not lines[above].strip():
        above -= 1
    if above >= 0 and lines[above].rstrip().endswith(":"):
        return False  # a list announced on the line above
    if k == at - 1:  # it starts its paragraph: the one before decides whether the list goes on across a blank line
        first = above
        while first > 0 and lines[first - 1].strip():
            first -= 1
        if first >= 0 and lines[first].startswith(dash):
            return False
    return True


class _History:
    """Where the next line that opens quoted or forwarded history stands after a line, for one message's lines. The
    markers are met in order, so each line is looked at once, however many markers the message holds."""

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines
        self._from: int | None = None  # the line the last look started after
        self._found = len(lines)  # what it found: no line between the two opens history

    def after(self, at: int) -> int:
        from engine.reply_split import opens_history

        if self._from is None or not self._from <= at < self._found:
            self._from = at
            lines = self._lines
            self._found = next((j for j in range(at + 1, len(lines)) if opens_history(lines[j])), len(lines))
        return self._found


def _lines_with_text(lines: list[str], start: int, stop: int, most: int) -> int:
    """How many lines with text stand from `start` up to `stop`, counted up to `most` and no further."""
    count = 0
    for j in range(start, stop):
        if lines[j].strip():
            count += 1
            if count >= most:
                break
    return count


def _signature(
    lines: list[str], at: int, markers: Iterable[str], history: _History, sender: _Sender
) -> tuple[int, int, bool]:
    """The signature the marker at `at` starts: where reading goes on after it, how many lines with words in them are
    left out, and whether the marker's own line stays. Left out are the sender's name and the contact lines right under
    the marker, up to the first line that is anything else (`_contact_line`): that one and all after it are read. Under
    a bare delimiter ("-- " with nothing after it) they may have blank lines between them when what follows is short; a
    marker with words takes lines under it only when the first is the sender's name, and a signed name only when the
    first is a title. A bare delimiter over text that is read stays, so the reader sees where the sender put it."""
    ends = history.after(at)
    under = _lines_with_text(lines, at + 1, ends, _SIGNATURE_LINES + 1)
    marker = next(m for m in markers if m and lines[at].startswith(m))
    bare = not lines[at][len(marker) :].strip()
    worded = any(c.isalpha() for c in marker)
    delimiter = bare and not worded
    count = 0 if delimiter else 1
    stop = j = at + 1
    first = True
    taken = 0
    while j < ends and taken < _SIGNATURE_LINES:
        line = lines[j].strip()
        if not line:
            if not delimiter or under > _SIGNATURE_LINES:
                break
            j += 1
            continue
        if first and not delimiter:
            contact = sender.is_named(line) if worded else _titled(line)
        else:
            contact = _contact_line(line, sender)
        if not contact:
            break
        first = False
        taken += 1
        j += 1
        stop = j
    count += taken
    stays = count == 0 and under > 0 and not _bare_delimiter(lines, at + 1, ends, marker)
    return stop, count, stays


def _bare_delimiter(lines: list[str], start: int, stop: int, marker: str) -> bool:
    """Whether the first line with text from `start` on is the delimiter again, with nothing after it."""
    line = next((lines[j] for j in range(start, stop) if lines[j].strip()), "")
    return line.strip() == marker.strip()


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
    kept_text = False  # whether a line with text has been kept
    history = _History(lines)
    sender = _Sender()
    signature = False
    marked: tuple[int, int] | None = None  # the last mark, while nothing is kept after it: its place, the lines it says
    i = 0
    while i < len(lines):
        line = lines[i]
        sender.meet(line)
        # A marker on the first line is the message's own text: nothing above it is cut.
        stays = not kept_text or not _marker_line(lines, i, settings.signature_markers, history, sender)
        count = 0
        after = i + 1
        if not stays:
            after, count, stays = _signature(lines, i, settings.signature_markers, history, sender)
        if stays:
            if line.strip():
                if marked is not None:
                    kept.append("")  # the mark stands on its own, never as part of the words after it
                kept_text, marked = True, None
            kept.append(line)
        elif count:
            signature = True
            if marked is not None:  # signatures with nothing between them are said once
                marked = (marked[0], marked[1] + count)
                kept[marked[0]] = signature_mark(marked[1])
            else:
                kept.append("")
                marked = (len(kept), count)
                kept.append(signature_mark(count))
        i = after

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
