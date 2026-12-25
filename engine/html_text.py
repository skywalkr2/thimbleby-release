"""Markup turned into plain text, for text that arrives from any source (design 6.2, 6.22).

Some mail carries HTML in a part that is labeled as plain text, and a calendar description or a feed entry can too.
Whatever the source, the words are read as text: `as_text` leaves ordinary text as it is and converts text that holds
markup, so no question, quote, packet or stored text shows tags. Only the standard library reads the markup.

The conversion keeps one line per block element, a table row on one line, drops what the page never shows (scripts,
styles, the head), decodes entities, writes a link as "text (address)" only when the address differs from the text (a
link never closed too: where a block closes over it, another link starts or the page ends), and collapses runs of blank
lines. Lines before the first line that holds a tag (the headers of a mail) are kept as they are. Struck-through text
(`s`, `strike`, `del`, or a line-through style) is kept inside `CROSSED_OUT`, so what its writer took back is never read
as current.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import quote

#: Tag names that mark text as markup. A tag with attributes counts only when an attribute has a value, so a stray
#: "<" and ">" around a few words of prose is not read as a tag. The attributes are read up to their first "=" and then
#: to the tag's end, and neither part reads past a "<", so a search takes time in line with the text's length whatever
#: runs of spaces or "=" it holds.
_NAMES = (
    "html|head|body|meta|title|style|script|table|thead|tbody|tfoot|tr|td|th|div|p|br|hr|span|a|img|ul|ol|li|dl|dt|dd"
    "|h[1-6]|b|i|u|em|strong|font|center|blockquote|pre|section|article|header|footer|nav|form|label|small|sub|sup"
)
_TAG = re.compile(rf"</?(?:{_NAMES})(?:\s[^<>=]*=[^<>]*|\s*/?)>|<!doctype\s+html|<!--", re.IGNORECASE)
#: Elements whose start and end each begin a new line. A line break (`br`) adds a line of its own, so two in a row leave
#: a blank line; the boundaries of the elements below never do.
_BLOCKS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "caption",
        "center",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "html",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "tfoot",
        "thead",
        "tr",
        "ul",
    }
)
_CELLS = frozenset({"td", "th"})
#: Elements with no end tag, which never stay open.
_VOID = frozenset({"br", "hr", "img", "meta", "link", "input", "wbr", "col", "area", "base", "source"})
#: Elements whose content is never shown.
_HIDDEN = frozenset({"script", "style", "head", "template", "noscript"})
#: Elements that belong in a page's head. Any other element opening ends a head left open, as HTML lets a writer leave
#: out `</head>`.
_HEAD_ONLY = frozenset({"html", "head", "title", "meta", "link", "style", "script", "base", "noscript", "template"})
#: Markup at least this long that shows no text is read again with its tags stripped, so a page the reader couldn't
#: follow (a style or title never closed) is never taken as empty.
_FALLBACK_CHARS = 64
#: A tag, read up to its end or the next "<", so a search takes time in line with the text's length.
_ANY_TAG = re.compile(r"<[^<>]*>")
_TAG_NAME = re.compile(r"</?([a-z][a-z0-9]*)")
#: Elements whose text the stripped reading drops, when they are closed.
_DROPPED = frozenset({"script", "style", "title", "template", "noscript"})
#: Characters that take no space on a page: zero-width marks and soft hyphens that mail adds as padding.
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍‎‏⁠﻿͏­"))
#: How text its writer crossed out is written, so it is read as taken back and never acted on. The one place the
#: marker is spelled; every reader of a file or a page that can show a strike-through uses it (`crossed_out`).
CROSSED_OUT = "[crossed out: {text}]"
_STRIKE_TAGS = frozenset({"s", "strike", "del"})
#: Where a style attribute's declarations (and the quoted words inside one) end: a style crosses its text out when one
#: stretch between these says `text-decoration` and later `line-through`. Each stretch is looked at once, so a style of
#: any length is read in time in line with it.
_DECLARATION_END = re.compile(r"[;\"']")
#: The zeros a numeric character reference starts with, decimal or hexadecimal, when another digit follows them: they
#: change nothing about which character it is, and thousands of them pass the same limit.
_LEADING_ZEROS = re.compile(r"(&#)0+(?=[0-9])|(&#[xX])0+(?=[0-9a-fA-F])")
#: A numeric character reference past the largest character (eight or more decimal digits after any leading zeros, or
#: seven or more hex digits), which the standard library reads as the unknown character, as here, but refuses with an
#: error once its digits pass the integer conversion limit.
_PAST_LAST_CHARACTER = re.compile(r"&#(?:0*[1-9][0-9]{7,}|[xX]0*[1-9a-fA-F][0-9a-fA-F]{6,});?")
_BOUNDARY = "\x00"
#: Blank space around block boundaries. A match starts only where a stretch of blanks starts, which is where its
#: match would start anyway, so a long stretch of blanks with no boundary after it is read once.
_BOUNDARIES = re.compile(r"(?<![ \t\xa0])[ \t\xa0]*\x00(?:[ \t\xa0]*\x00)*")
_SPACES = re.compile(r"[ \t\r\f\v\xa0]+")
_SCHEME = re.compile(r"^(?:https?://|mailto:)", re.IGNORECASE)
_SKIPPED_LINKS = ("#", "javascript:", "tel:", "cid:", "data:")


def _struck_style(style: str) -> bool:
    """Whether a style attribute crosses its text out: one declaration says `text-decoration` and then
    `line-through`."""
    if "line-through" not in style.lower():
        return False
    for part in _DECLARATION_END.split(style.lower()):
        at = part.find("text-decoration")
        if at >= 0 and part.find("line-through", at + len("text-decoration")) >= 0:
            return True
    return False


def known_characters(markup: str) -> str:
    """The markup, ready for the standard library's reader (every caller passes markup through here first), with the
    leading zeros of each numeric character reference dropped, and each reference past the largest character written as
    the unknown character. Both are how it reads anyway, so a reference of thousands of digits never stops the reading
    with an error."""
    if "&#" not in markup:
        return markup
    return _PAST_LAST_CHARACTER.sub("\ufffd", _LEADING_ZEROS.sub(r"\1\2", markup))


def _attribute(attrs: list[tuple[str, str | None]], name: str) -> str:
    """An attribute's value as a mail program reads it: the first one when it is given more than once."""
    return next((value for given, value in attrs if given == name), None) or ""


def crossed_out(text: str) -> str:
    """Text its writer crossed out, marked as taken back; nothing for text that is only space."""
    words = " ".join(text.split())
    return CROSSED_OUT.format(text=words) if words else ""


def looks_like_html(text: str) -> bool:
    """Whether the text holds markup: a known tag, a doctype or a comment, not just a "<" in prose."""
    return _TAG.search(text) is not None


#: What a browser takes out of a link's address before it follows it.
_LINE_MARKS = re.compile(r"[\t\r\n]")
#: Characters an address never holds as they are: spaces and line ends of any alphabet, control characters, and marks
#: that turn the direction of the text after them.
_NOT_IN_ADDRESS = re.compile(r"[\s\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def _one_word(address: str) -> str:
    """A link's address as one unbroken word that can't close the brackets it is written in, so what follows it in the
    text is never taken for another address: spaces and marks nobody sees are written as a browser sends them, and so
    are its brackets when they don't pair up."""
    address = _NOT_IN_ADDRESS.sub(lambda m: quote(m.group()), address)
    depth = 0
    for mark in address:
        depth += (mark == "(") - (mark == ")")
        if depth < 0:
            break
    return address if depth == 0 else address.replace("(", "%28").replace(")", "%29")


def _same(address: str, shown: str) -> bool:
    """Whether a link's address says nothing the link's text does not."""

    def plain(value: str) -> str:
        return _SCHEME.sub("", " ".join(value.split())).rstrip("/").lower()

    return plain(address) == plain(shown)


_CROSSED_START, _CROSSED_END = CROSSED_OUT.split("{text}")
#: How many characters past twice its address's length a link's text may have and still be compared with the address.
_LINK_TEXT_PADDING = 2048
#: The most parts, and the most crossed-out elements, a link's text may hold and still be put together to compare with
#: its address: empty elements and line breaks add these without adding characters, and a text the address could be
#: written as needs few of them.
_LINK_TEXT_PIECES = 64


def _kept_chars(text: str) -> int:
    """How many characters of a text a link's address could be compared with: neither space, "/" nor a boundary."""
    return len("".join(text.split())) - text.count("/") - text.count(_BOUNDARY)


class _Reader(HTMLParser):
    """The text of a page, as parts in page order. A struck element is marked by where its parts start and end, and
    written as crossed out only when the text is put together, once, so nesting never copies the same text again; a
    link's text is put together only when it could be the link's own address. Both take time in line with the page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # Running counts up to each part: parts with a word in them, characters a link's text keeps, all characters.
        self._words = [0]
        self._kept = [0]
        self._chars = [0]
        self.hidden = 0
        self.head = 0  # how many heads are open, each counted in `hidden` too
        # The link that is open, one at a time as on a page: its address and where its text starts. For it, the block
        # elements opened inside it and still open, by tag, and whether it holds a picture.
        self.link: tuple[str, int] | None = None
        self.link_blocks: dict[str, int] = {}
        self.link_picture = False
        self.pre = 0
        self.open: dict[str, int] = {}
        # Each struck element still open: its tag, how many of that tag were open when it began, where its text starts.
        self.struck: list[tuple[str, int, int]] = []
        # The struck elements closed so far: for the part each starts at, where each ends, the outermost first.
        self.crossed: dict[int, list[int]] = {}

    def _add(self, text: str) -> None:
        self.parts.append(text)
        self._words.append(self._words[-1] + (1 if text.replace(_BOUNDARY, " ").strip() else 0))
        self._kept.append(self._kept[-1] + _kept_chars(text))
        self._chars.append(self._chars[-1] + len(text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.head and tag not in _HEAD_ONLY:  # the body began with the head never closed: the head ends here
            self.hidden = max(0, self.hidden - self.head)
            self.head = 0
        if tag == "head":
            self.head += 1
        if tag not in _VOID and not self.hidden:
            self.open[tag] = self.open.get(tag, 0) + 1
            if tag in _STRIKE_TAGS or _struck_style(_attribute(attrs, "style")):
                self.struck.append((tag, self.open[tag], len(self.parts)))
        if tag in _HIDDEN:
            self.hidden += 1
        elif self.hidden:
            return
        elif tag == "br":
            self._add("\n")
        elif tag in _BLOCKS:
            self._opens_in_link(tag)
            self._add(_BOUNDARY)
            self.pre += tag == "pre"
        elif tag in _CELLS:
            self._opens_in_link(tag)
            self._add(" ")
        elif tag == "a":
            before = len(self.parts)
            self._end_link()  # a link ends where the next one starts
            if len(self.parts) > before:
                self._add(" ")  # its address never runs into the next one's text
            self.link, self.link_blocks, self.link_picture = (_attribute(attrs, "href"), len(self.parts)), {}, False
        elif tag == "img":
            self.link_picture = True

    def _opens_in_link(self, tag: str) -> None:
        if self.link is not None:
            self.link_blocks[tag] = self.link_blocks.get(tag, 0) + 1

    def _closes_in_link(self, tag: str) -> None:
        """A block or cell closes: one that was opened before the open link closes over it, and the link ends there. A
        link with nothing shown yet goes on into the next block, as it does on a page."""
        if self.link is None:
            return
        if self.link_blocks.get(tag):
            self.link_blocks[tag] -= 1
        elif self.link_picture or self._words[-1] > self._words[self.link[1]]:
            self._end_link()

    def _end_link(self, closed: bool = False) -> None:
        """Write the open link's address after its text, unless the text is that address. A link that shows nothing (no
        word, no picture) and was never `closed` is nothing a person could follow, so nothing is written for it."""
        if self.link is None:
            return
        (address, start), self.link = self.link, None
        address = _LINE_MARKS.sub("", address).strip()
        if not address or address.lower().startswith(_SKIPPED_LINKS):
            return
        if not closed and not self.link_picture and self._words[-1] == self._words[start]:
            return
        # A text with more kept characters than the address (and its scheme) has can't be the address written
        # out, and one padded with thousands of spaces, line breaks or empty elements is taken not to be; only a
        # text that could be is put together to compare.
        could_be = (
            self._kept[-1] - self._kept[start] <= len(address) + len("mailto:")
            and self._chars[-1] - self._chars[start] <= 2 * len(address) + _LINK_TEXT_PADDING
            and len(self.parts) - start <= _LINK_TEXT_PIECES
        )
        joined = self._joined(start, _LINK_TEXT_PIECES) if could_be else None
        shown = " ".join(joined.split()) if joined is not None else None
        if shown is None or not _same(address, shown):
            address = _one_word(address)
            self._add(f" ({address})" if shown is None or shown else address)

    def close(self) -> None:
        super().close()
        self._end_link()  # one still open at the page's end

    def handle_endtag(self, tag: str) -> None:
        if self.open.get(tag) and not self.hidden:
            if self.struck and self.struck[-1][:2] == (tag, self.open[tag]):
                _, _, start = self.struck.pop()
                # Kept in the order they close: one that starts at the same part as another and closes later holds it.
                self.crossed.setdefault(start, []).append(len(self.parts))
            self.open[tag] -= 1
        if tag == "head" and not self.head:
            return  # a head already ended by the body opening
        if tag == "head":
            self.head -= 1
        if tag in _HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif self.hidden:
            return
        elif tag in _BLOCKS:
            self._closes_in_link(tag)
            self._add(_BOUNDARY)
            self.pre = max(0, self.pre - (tag == "pre"))
        elif tag in _CELLS:
            self._closes_in_link(tag)
            self._add(" ")
        elif tag == "a":
            self._end_link(closed=True)

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self._add(data if self.pre else re.sub(r"\s+", " ", data))

    def text(self, start: int = 0) -> str:
        """The parts from `start` on put together, each struck element that closed inside them written as crossed out:
        its words joined by single spaces inside the marker, or nothing when it holds no word."""
        return self._joined(start, None) or ""

    def _joined(self, start: int, most: int | None) -> str | None:
        """`text(start)`, or None once more than `most` crossed-out elements are met, when `most` is given."""
        met = 0
        out: list[str] = []
        # The struck elements being written, by the part each ends at, and for each whether a word was written in it
        # and whether space came after the last one.
        inside: list[int] = []
        wrote, space = False, False
        end = len(self.parts)
        at = start
        while at < end:
            skipped = False
            for stop in reversed(self.crossed.get(at, ())):  # the outermost first
                met += 1
                if most is not None and met > most:
                    return None
                if stop > end or stop == at:  # one that holds no part is written as nothing
                    continue
                if self._words[stop] == self._words[at]:  # nothing but space: written as nothing
                    at, skipped = stop, True
                    break
                if inside and wrote and space:
                    out.append(" ")
                out.append(_CROSSED_START)
                inside.append(stop)
                wrote, space = False, False
            if not skipped:
                part = self.parts[at]
                if not inside:
                    out.append(part)
                else:
                    plain = part.replace(_BOUNDARY, " ")
                    words = plain.split()
                    if words:
                        if wrote and (space or plain[0].isspace()):
                            out.append(" ")
                        out.append(" ".join(words))
                        wrote, space = True, plain[-1].isspace()
                    elif plain:
                        space = True
                at += 1
            while inside and inside[-1] == at:
                inside.pop()
                out.append(_CROSSED_END)
                wrote, space = True, False
        return "".join(out)


def _lines(text: str) -> str:
    """Text with each line's spaces tidied and runs of blank lines made one blank line."""
    out: list[str] = []
    for line in _BOUNDARIES.sub("\n", text.translate(_INVISIBLE)).split("\n"):
        line = _SPACES.sub(" ", line).strip()
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _stripped(markup: str) -> str:
    """The markup's text with its tags taken out, as a second reading of a page the reader found no text in:
    comments and closed scripts, styles and titles are dropped, every other tag is a space (a block's a new line),
    and entities are decoded. One pass: a kind of element found never closed is not searched for again."""
    from html import unescape

    lower = markup.lower()
    out: list[str] = []
    never_closed: set[str] = set()
    at, n = 0, len(markup)
    while at < n:
        start = markup.find("<", at)
        if start < 0:
            out.append(markup[at:])
            break
        out.append(markup[at:start])
        if markup.startswith("<!--", start):
            end = markup.find("-->", start + 4)
            at = n if end < 0 else end + 3
            continue
        tag = _ANY_TAG.match(markup, start)
        if tag is None:  # a "<" that opens no tag is text
            out.append("<")
            at = start + 1
            continue
        at = tag.end()
        name = _TAG_NAME.match(lower, start)
        word = name.group(1) if name else ""
        if word in _DROPPED and not lower.startswith("</", start) and word not in never_closed:
            end = lower.find(f"</{word}", at)
            if end < 0:
                never_closed.add(word)  # its text is kept: there is no end to drop it up to
            else:
                close = markup.find(">", end)
                at = n if close < 0 else close + 1
                continue
        out.append(_BOUNDARY if word in _BLOCKS or word == "br" else " ")
    return _lines(unescape("".join(out)))


def to_text(markup: str) -> str:
    """The text a page of markup shows. Markup of some length that shows no text (its head, a style or a title never
    closed, which mail programs still show) is read again with its tags stripped, so its words are never lost."""
    markup = known_characters(markup)
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    text = _lines(reader.text())
    if not text and len(markup) >= _FALLBACK_CHARS:
        return _stripped(markup)
    return text


def carries_structured_data(text: str) -> bool:
    """Whether a text might carry structured data (a booking's JSON-LD or microdata), which is read from its markup."""
    lowered = text.lower()
    return "application/ld+json" in lowered or "itemscope" in lowered


def as_text(text: str, *, keep_structured: bool = True) -> str:
    """The text itself when it holds no markup; otherwise its lines before the first one with a tag as they are, and
    the rest as the text the markup shows. A text that carries structured data is kept as it came by default, since
    that data is read from its markup (a booking); `keep_structured=False` converts it too, for what is only shown."""
    if keep_structured and carries_structured_data(text):
        return text
    found = _TAG.search(text)
    if found is None:
        return text
    start = text.rfind("\n", 0, found.start()) + 1
    head, rest = text[:start], to_text(text[start:])
    return f"{head}{rest}" if rest else head.rstrip()
