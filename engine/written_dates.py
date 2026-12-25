"""Dates in the words of a message: written as the workspace's date format writes a day, with no zero before the day
of the month, and never as year-month-day. A day in another year than the present one says its year, as it does on the
screens (design 7.12). Plain functions on text and days; they read no records or settings, and the computer's date only
when the caller gives no present day."""

from __future__ import annotations

import re
from datetime import date

#: A date written year-month-day that stands alone: one inside a file's name, an order number or an address is part of
#: that name and is left as written.
_ISO_DAY = re.compile(r"(?<![\w/\\-])(?<!\w[.:#])(\d{4})-(\d{2})-(\d{2})(?![\w/\\-]|\.\w)")
#: The codes of a date format that already say the year.
_YEAR_CODES = re.compile(r"%[YyGgcxD]")


def present_day() -> date:
    """The computer's own date, for a day written where the caller has no moment of its own."""
    return date.today()


def dated(fmt: str, day: date, present: date | None = None) -> str:
    """The date format a day is written in: as given, with the year after it when the day is in another year than the
    present one and the format says none."""
    if day.year == (present or present_day()).year or _YEAR_CODES.search(fmt.replace("%%", "")):
        return fmt
    return f"{fmt}/%Y" if fmt.endswith(("/%d", "/%m")) else f"{fmt}, %Y"


def day_words(day: date, fmt: str, present: date | None = None) -> str:
    """A day in a date format (strftime codes), with the day of the month written without a zero before it, and with
    its year when it isn't the present one."""
    fmt = dated(fmt, day, present)
    return day.strftime(fmt.replace("%%", "\0").replace("%d", str(day.day)).replace("\0", "%%"))


def plain_dates(text: str, fmt: str, present: date | None = None) -> str:
    """The text with each date written year-month-day written in the date format instead. A date that isn't a real
    day, or is part of a name or a code, is left as it was written."""

    def one(found: re.Match[str]) -> str:
        try:
            return day_words(date(int(found[1]), int(found[2]), int(found[3])), fmt, present)
        except ValueError:
            return found[0]

    return _ISO_DAY.sub(one, text)
