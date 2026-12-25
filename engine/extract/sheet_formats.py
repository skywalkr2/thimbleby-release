"""How a spreadsheet's cell shows its number (design 6.2): a day, a time or a percentage is kept as a bare number, and
only the cell's number format says which it is. `shown_as` gives the day, time or percentage a number stands for, or
None for a number that stays as it is stored.

Days are written as ISO days and times on the 24-hour clock, whatever order the format puts them in, so they read the
same in every file. What a format leaves out is left out here too (a month and a year give `2027-03`), as the program
itself doesn't show it.
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta
from functools import lru_cache

#: The number formats every program knows by their number alone, which a file may use without writing their code.
BUILT_IN = {
    9: "0%",
    10: "0.00%",
    14: "yyyy-mm-dd",
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: "yyyy-mm-dd h:mm",
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mm:ss.0",
    # The days and times of East Asian versions: which of the two some of them are depends on the language, so these
    # are the ones that are days in every one.
    **dict.fromkeys((27, 28, 29, 30, 31, 36, 50, 51, 52, 53, 54, 57, 58), "yyyy-mm-dd"),
}
#: How much of a format code is read: programs allow 255 characters, and its first part is what counts.
MAX_CODE = 255
#: The last day such programs count (the end of the year 9999), and the day they count that never was.
_LAST_DAY = 2_958_465
_NO_SUCH_DAY = 60
_DAY_SECONDS = 86_400

#: What a format code writes as it is, or uses for space, color or language: no part of what kind of number it is.
_WRITTEN = re.compile(r'"[^"]*"?|\\.|_.|\*.')
_ELAPSED = re.compile(r"\[(h+|m+|s+)\]")
_BRACKETS = re.compile(r"\[[^\]]*\]")
_NOT_DATES = re.compile(r"general|am/pm|a/p|e[+-]")


@lru_cache(maxsize=1024)
def _kind(code: str) -> tuple[str, bool]:
    """The letters of a format code that say what its number is (its first part, the one for a plain positive number),
    with an elapsed time's brackets taken off, and whether it had them."""
    bare = _WRITTEN.sub("", code[:MAX_CODE]).split(";", 1)[0].lower()
    elapsed = bool(_ELAPSED.search(bare))
    bare = _BRACKETS.sub("", _ELAPSED.sub(r"\1", bare))
    return _NOT_DATES.sub("", bare), elapsed


def _day(days: int, from_1904: bool, letters: str) -> str | None:
    if from_1904:
        found = date(1904, 1, 1) + timedelta(days=days)
    elif days == _NO_SUCH_DAY:
        return "1900-02-29"
    elif days < 1:
        return None
    else:
        found = date(1899, 12, 31 if days < _NO_SUCH_DAY else 30) + timedelta(days=days)
    if "d" in letters:
        return found.isoformat()
    return found.isoformat()[:7] if "m" in letters else f"{found.year:04d}"


def _clock(seconds: int, letters: str) -> str:
    hours, rest = divmod(seconds, 3600)
    clock = f"{hours:02d}:{rest // 60:02d}"
    return f"{clock}:{rest % 60:02d}" if "s" in letters else clock


def _percentage(number: float) -> str:
    """A percentage to two places at most, with no zeros that say nothing."""
    return f"{number * 100:.2f}".rstrip("0").rstrip(".").replace("-0%", "0%") + "%"


def shown_as(value: str, code: str, *, from_1904: bool = False) -> str | None:
    """The day, time or percentage a cell's stored number stands for under this format code, or None when the number
    stays as it is: any other format, and a number that is no day."""
    letters, elapsed = _kind(code)
    percentage = "%" in letters
    days, times = bool(set("yd") & set(letters)), bool(set("hs") & set(letters))
    days = days or ("m" in letters and not times)
    if not (percentage or days or times):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    if percentage:
        return _percentage(number) if abs(number) < 1e12 else None
    if not 0 <= number < _LAST_DAY + 1:
        return None
    seconds = round(number * _DAY_SECONDS)  # a time is a fraction of a day, kept to about a thousandth of a second
    if elapsed and not days:
        return _clock(seconds, letters)
    whole, left = divmod(seconds, _DAY_SECONDS)
    if not days:
        return _clock(left, letters)
    if whole > _LAST_DAY or (day := _day(whole, from_1904, letters)) is None:
        return None
    return f"{day} {_clock(left, letters)}" if times else day
