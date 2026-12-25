"""A project that is stopped, and its summary (design 6.6, 6.7).

A project's summary is a few lines, and the assistant may write a new one from an input about something else. What the
old one said still holds until something says it ended, so a stop or a pause in it is shown to the assistant first, and
a new summary that leaves it out, when the input says nothing of it, goes back once. The words are the language's
(`project_stop_words`, `project_restart_words`); whether the stop is over is the assistant's to say.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")


def _first(text: str, words: Iterable[str]) -> int | None:
    """Where the first of the words stands in a text (whole words, ignoring case), or None."""
    known = "|".join(re.escape(w.strip()) for w in words if w.strip())
    found = re.search(rf"(?<!\w)(?:{known})(?!\w)", text, re.IGNORECASE) if known else None
    return found.start() if found else None


def stop_in(text: str | None, stop: Iterable[str], restart: Iterable[str]) -> str | None:
    """The sentence of a summary that says the project is stopped, or None. One where a word that ends a stop comes
    first ("no longer on hold", "resumed after the pause") says the opposite."""
    stop, restart = list(stop), list(restart)
    for sentence in _SENTENCES.split(text or ""):
        at = _first(sentence, stop)
        if at is None:
            continue
        ended = _first(sentence, restart)
        if ended is None or ended > at:
            return sentence.strip()
    return None


def left_out(old: str | None, new: str, heard: str, stop: Iterable[str], restart: Iterable[str]) -> str | None:
    """The stop the summary there is states and a new one leaves out while the input says nothing of it, or None."""
    stop, restart = list(stop), list(restart)
    said = stop_in(old, stop, restart)
    if said is None or _first(new, stop) is not None or _first(heard, [*stop, *restart]) is not None:
        return None
    return said


def shown(summary: str | None, limit: int, stop: Iterable[str], restart: Iterable[str]) -> str:
    """A summary as one line of at most `limit` characters for the assistant: a longer one is cut and says so, and a
    stop it would lose is put first. Empty with no summary, or a limit of 0."""
    whole = " ".join((summary or "").split())
    if not whole or limit <= 0:
        return ""
    if len(whole) <= limit:
        return whole
    said = stop_in(summary, stop, restart)
    cut = whole[:limit].rsplit(" ", 1)[0]
    if said and " ".join(said.split()) not in cut:
        cut = f"{' '.join(said.split())} {whole}"[:limit].rsplit(" ", 1)[0]
    return f"{cut} ... (cut)"
