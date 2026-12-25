"""Turning the bytes of a text file into text (design 6.2), in the encodings that programs save text in: the mark a
file starts with decides, then the character set it declares, then UTF-8, then the code page of Windows in the West,
which programs there still save plain text and tables in without saying so. A file that declares UTF-16 and is not
written in it, as many programs save their XML, is read as what it is."""

from __future__ import annotations

import codecs
import re

_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
#: The character sets text is written in, by Python's name for each. A declared one outside these is not used: some of
#: the names Python knows are no character set at all, or take time with the square of a text's length.
_CHARSETS = re.compile(
    r"ascii|utf-8|utf-16(-[lb]e)?|cp(125\d|43[27]|85[0257-8]|86[26]|874|93[26]|949|950)|iso8859-\d{1,2}|koi8-[rut]"
    r"|shift_jis(_2004|x0213)?|euc_(jp|kr)|iso2022_(jp|kr)(_\w+)?|gb2312|gbk|gb18030|big5(hkscs)?|johab|tis-620"
    r"|mac-(roman|cyrillic|greek|latin2|turkish)"
)
#: The sets a file with no mark is read in anyway: UTF-8 first, as files that are UTF-8 after all declare these too,
#: then the Windows code page, which holds every letter of the other two.
_USUAL = ("ascii", "iso8859-1", "cp1252")
#: Where a page or an XML file says its character set, and how far into it that is looked for.
_DECLARED = re.compile(rb"""(?:charset|encoding)\s*=\s*["']?\s*([A-Za-z0-9][A-Za-z0-9_.:-]{0,40})""", re.IGNORECASE)
_DECLARED_WITHIN = 4096
#: How a page or an XML file written in UTF-16 with no mark starts: its first "<", two bytes wide.
_WIDE_STARTS = {b"<\0": "utf-16-le", b"\0<": "utf-16-be"}


def _known(charset: str) -> str | None:
    """Python's name for a declared character set, or None for one that isn't used."""
    try:
        name = codecs.lookup(charset).name
    except (LookupError, ValueError):
        return None
    return name if _CHARSETS.fullmatch(name) else None


def declared_in(data: bytes) -> str:
    """The character set a page or an XML file says it is written in, or "" when it says none."""
    found = _DECLARED.search(data[:_DECLARED_WITHIN])
    return found.group(1).decode("ascii") if found else ""


def decoded(data: bytes, charset: str = "") -> str | None:
    """The text these bytes hold, or None when they are no text in an encoding that can be read. `charset` is what the
    file, or the message it came in, says it is written in."""
    for mark, encoding in _MARKS:
        if data.startswith(mark):
            return _as(data, encoding)
    named = _known(charset) if charset else None
    wide = _WIDE_STARTS.get(data[:2])
    if wide is not None or (named or "").startswith("utf-16"):
        named = wide or _wide(data, str(named))
    if named is not None and named not in _USUAL and (text := _as(data, named)) is not None:
        return text
    if (text := _as(data, "utf-8")) is not None:
        return text
    return None if b"\0" in data else _as(data, "cp1252")


def _wide(data: bytes, named: str) -> str | None:
    """The UTF-16 these bytes are written in when they are said to be, or None when they are not: with no mark, plain
    letters, spaces and line ends in it are each a zero byte beside the letter, so bytes with none are something else,
    and the side the zero bytes are on says which half comes first."""
    head = data[:_DECLARED_WITHIN]
    if b"\0" not in head:
        return None
    if named != "utf-16":
        return named
    return "utf-16-be" if head[::2].count(0) > head[1::2].count(0) else "utf-16-le"


def _as(data: bytes, encoding: str) -> str | None:
    try:
        return data.decode(encoding)
    except (UnicodeError, ValueError):
        return None
