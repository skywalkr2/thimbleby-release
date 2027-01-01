"""A saved day in a few words (design 7.7, "Timeline"): what it is and for whom, for a lane that has room for no more.
The fact's own sentence is never changed and is shown whole wherever there is room. The short form is made of the
fact's own words only: the day is taken off (the lane says it), then the article and what follows the first clause, and
"refund window for Glass Orchard ends" becomes "Glass Orchard refund window ends". When that leaves no short form that
is sure, the words stay as they are, cut at a word. Plain rules, no AI."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from engine.dated_facts import locale_of, plain_line
from engine.dated_scan import pattern
from engine.document_dates import dates_with_places
from engine.due_phrases import date_phrases
from engine.language_words import language_words

#: The longest a short title may be: what a lane has room for beside its neighbors.
MOST = 48
_OPENS = re.compile(r"^(?:the|an?|your|our|my)\s+", re.IGNORECASE)
_TO_A_DAY = re.compile(r"[\s,(]*\b(?:on|by|before)\s*$", re.IGNORECASE)
#: What a title never ends on: the word wanted the day that was taken off.
_HANGS = re.compile(
    r"\b(?:on|by|before|until|till|through|from|since|after|for|of|to|at|in|with|and|or|is|are)\W*$", re.IGNORECASE
)
_NEXT_CLAUSE = re.compile(
    r"\s*(?:[,;:(]|\s[-–—]\s|\.(?:\s|$)|\b(?:and|but|or|so|at|when|which|unless|after|because|if)\b)", re.IGNORECASE
)
_SENTENCE = re.compile(r"(?<=[a-z0-9)])[.!?](?=\s+[A-Z])")
_FOR_WHOM = re.compile(
    r"^(?P<what>\w[a-z-]+(?: [a-z-]+){0,2}) (?:for|from|of|at|with) (?:(?:the|your|an?) )?"
    r"(?P<whom>[A-Z][\w'’&.-]*(?: (?:(?:of|and|&) )?[A-Z0-9][\w'’&.-]*)*)(?P<rest>(?: .*)?)$"
)


def _words(cfg: Any, *names: str) -> list[str]:
    return [str(w) for name in names for w in language_words(cfg.language, name)]


def _places(text: str, day: date, locale: str) -> tuple[list[tuple[int, int]], bool]:
    """Where a text names `day`, and whether it names another day too."""
    full = dates_with_places(text, locale)
    mine, other = [(a, b) for found, a, b in full if found == day], any(found != day for found, _, _ in full)
    for phrase in date_phrases(text):
        for m in re.finditer(rf"(?<!\w){re.escape(phrase)}(?!\w)", text):
            if any(a < m.end() and m.start() < b for _, a, b in full):
                continue
            if phrase.casefold() == day.strftime("%A").casefold() or any(
                found == day for found, _, _ in dates_with_places(f"{phrase}, {day.year}", locale)
            ):
                mine.append((m.start(), m.end()))
            else:
                other = True
    return sorted(mine), other


def _shortened(text: str, day: date, cfg: Any, locale: str) -> str | None:
    """A sentence as a short title, or None when what is left isn't sure to say the same."""
    text = _SENTENCE.split(text, maxsplit=1)[0].strip().rstrip(" .:;,")
    places, other = _places(text, day, locale)
    if other:
        return None
    ends = pattern(_words(cfg, "dated_end_words", "dated_deadline_words", "dated_renewal_words", "dated_expiry_words"))
    if places:
        before, after = text[: places[0][0]], text[places[-1][1] :]
        before = _TO_A_DAY.sub("", before).rstrip(" ,(")
        after = after.strip(" ,)") if not before else "" if _NEXT_CLAUSE.match(after) else after.rstrip()
        text = f"{before}{after}"
    # What the day is stands before the next clause, or the clause is no title of its own.
    for clause in _NEXT_CLAUSE.finditer(text):
        if ends and ends.search(text[: clause.start()]):
            text = text[: clause.start()]
            break
    opened = _OPENS.sub("", text.strip())
    first = opened.split(" ", 1)[0]
    named = _FOR_WHOM.match(opened)
    if named and ends:
        a_thing = first.islower() or first.casefold() in {
            w.casefold()
            for w in _words(
                cfg,
                "receipt_bill_words",
                "payment_words",
                "money_back_words",
                "dated_renewal_words",
                "dated_deadline_words",
            )
        }
        rest = named["rest"].strip()
        says = re.sub(r"^(?:is|are)\s+", "", rest, flags=re.IGNORECASE)
        if (
            a_thing
            and not ends.search(named["what"].split(" ", 1)[-1] if " " in named["what"] else "")
            and (not rest or ((found := ends.match(says)) is not None and found.start() == 0))
        ):
            opened = " ".join(
                part for part in (named["whom"], named["what"][:1].lower() + named["what"][1:], rest) if part
            )
    opened = opened.strip(" ,;:-–—")
    if len(opened.split()) < 2 or len(opened) > MOST or _HANGS.search(opened):
        return None
    return opened[:1].upper() + opened[1:]


def cut(text: str, most: int = MOST) -> str:
    """A text cut at a word, with an ellipsis when something was cut."""
    text = " ".join(text.split())
    if len(text) <= most:
        return text
    kept = text[:most].rsplit(" ", 1)[0].rstrip(" ,;:.-–—(")
    return f"{kept}…"


def short(cfg: Any, text: str, day: date, line: str | None = None) -> str:
    """A saved day's short title: from the everyday words it is told in when they hold (`line`, `Fact.on_line`), else
    from its own sentence, else that sentence cut at a word."""
    locale = locale_of(cfg)
    if locale is not None:
        for words in (plain_line(text, line), text):
            found = _shortened(words, day, cfg, locale) if words else None
            if found is not None:
                return found
    return cut(text)
