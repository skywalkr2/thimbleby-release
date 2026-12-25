"""Finding a password, an access or one-time code, a key, or a full account or card number in a text (design 6.7).

What marks one is mostly a word beside it ("the alarm code is ..."), so the words are English and live in the language
file (`secrets`), read here with their numbers and shapes. A card number is told by its length and check digit and an
international account number by its own, and a key by its shape, with no word at all. A number that names a parcel, an
order, a booking, a flight, a place, a phone or a postcode is none of these: nothing calls it a password or an access
code, and a word that leads such a number rules a card number out.

One finder for every place that asks: what the assistant writes down from outside content, what it drafts for someone
else, and what the readable export holds. It never says what to do about one; `engine/secrets_kept.py` does. A list of
words is never complete, so what the app says of itself is that it leaves out what it recognizes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

from engine import id_words
from engine.language_words import language_words

#: The lists of the language file's `secrets` group, in the order the finder is built from them.
LISTS = (
    "labels",
    "phrase_labels",
    "account_labels",
    "code_labels",
    "code_context_words",
    "link_words",
    "place_words",
    "lead_words",
    "plain_values",
    "number_words",
    "give_words",
    "keep_back_words",
    "refusing_words",
    "earlier_words",
    "newer_words",
    "leaving_words",
    "later_words",
    "greeted_words",
    "lacking_words",
    "put_back_words",
    "cause_words",
    "put_words",
    "reader_words",
    "not_keeping_words",
    "short_labels",
    "place_labels",
    "lock_labels",
    "your_words",
    "gap_words",
    "pair_labels",
    "plain_code_words",
    "map_words",
    "use_words",
    "entry_words",
    "key_starts",
    "link_names",
    "opening_words",
    "draft_words",
    "message_words",
    "person_words",
    "greeting_words",
    "card_names",
    "iban_names",
    "key_names",
    "to_words",
    "for_words",
    "and_words",
    "pointing_words",
    "follow_words",
    "below_words",
    "list_words",
    "list_labels",
)
#: The fewest letters and digits a value has: two digits after "PIN" say how long it is, not what it is.
_LEAST = 3
#: How much of a long run is looked at first, to tell a value from a row of marks.
_GLANCE = 24
#: The fewest letters and digits for a value to be looked for on its own, with no word beside it to mark it.
_ALONE = 4
_YEAR = re.compile(r"(?:19|20)\d\d")
#: What stands right after, or right before, a year that is part of a day written in numbers.
_DAY_AFTER, _DAY_BEFORE = (
    re.compile(r"[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)"),
    re.compile(r"(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.]\Z"),
)
#: What stands between a name and its password on one line.
_PAIRED = re.compile(r"[^\s/|:=]\s{0,4}[/|:=]\s{0,4}[*_`\"'(]{0,3}\Z")
#: The fewest digits of a full account number: the last four of one identify nothing alone.
_ACCOUNT_DIGITS = 8
#: The fewest digits of a value beside a word that marks it with no "is" or colon between them.
_UNLINKED_DIGITS = 4
#: The fewest letters and digits of the next value of a list with only spaces before it.
_BESIDE = 6
#: How far, in characters, the words that make a bare "code" a one-time code may stand from it.
_CONTEXT = 240
#: How much of an unbroken run of characters is looked at to tell whether it is a value. What is one is taken whole,
#: however long it is; the rest of the run is never read again for each word in it.
_JUDGED = 200
#: The fewest characters of a value carried in a link, so a page number or a name in one is none.
_LINK_VALUE = 16
#: What may stand between the digits of a number, or the parts of a value, written another way.
_GAP = r"[\s.,_\-\u00ad\u00b7\u200b-\u200d\u2010-\u2015\u2060\ufeff]"
#: What may stand between the letters or digits of a value the person marked, in words they are asked about: a mark, a
#: line that ended in the middle of it, or a tag.
_LOOSE = rf"(?:{_GAP}|</?[A-Za-z][^<>\n]{{0,60}}>){{0,3}}"
_ANY_TAG = re.compile(r"</?[A-Za-z][^<>\n]{0,60}>")
#: The most digits of a marked number that may as well be a room, a count or an amount.
_SHORT_NUMBER = 4
#: Where one thing said ends and the next begins.
_SAID_ENDS = re.compile(r"[.!?;](?=\s|$)|\n")
#: What may stand between a word for a password and the value after it, set off by commas ("the password, again, is").
_ONCE_MORE = re.compile(r",[^,\n]{1,40},\s{1,4}\S{2,4}")
#: What a line is about, when it begins with that and a colon ("Wifi: ...").
_HEADED = re.compile(r"[ \t]{0,8}([^:=\n]{1,60})[:=]")
#: A scheme is short, so a long run with no address in it isn't read again from each of its letters.
_URL = re.compile(r"\b[a-z][a-z0-9+.-]{0,30}://\S+", re.IGNORECASE)
_USERINFO = re.compile(r"://[^\s/@:]+:([^\s/@]{3,})@")
_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|\Z)", re.DOTALL
)
#: A key a service gives out: a short name, a mark and a long run of letters and digits in both cases.
_KEY = re.compile(r"(?<![\w/@.-])[A-Za-z]{2,8}[-_](?:[A-Za-z0-9]{2,12}[-_]){0,3}([A-Za-z0-9]{20,})(?![\w-])")
#: A signed token of three parts, and one sent as a header's value.
_SIGNED = re.compile(r"(?<![\w.-])eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*")
_BEARER = re.compile(r"(?<!\w)bearer\s{1,4}([\w.~+/=-]{16,})", re.IGNORECASE)
#: A setting written as a program reads it, whose name ends by saying it holds one ("mail_password=...").
_SETTING = re.compile(
    r"(?<![\w-])[A-Za-z][A-Za-z0-9]{0,30}(?:_[A-Za-z0-9]{1,30}){0,6}_(?:key|token|secret|password|passwd|pwd|pass)"
    r"[\"']?\s{0,4}[=:]\s{0,4}[\"']?(?=[^\s\"'])",
    re.IGNORECASE,
)
_BETWEEN = r"[ .\u00a0\u202f\u2010\u2011-]{1,2}"
_CARD = re.compile(
    rf"(?<![\w.,/-])(?:\d{{4}}{_BETWEEN}\d{{4}}{_BETWEEN}\d{{4}}{_BETWEEN}\d{{4}}(?:{_BETWEEN}\d{{3}})?"
    rf"|\d{{4}}{_BETWEEN}\d{{6}}{_BETWEEN}\d{{4,5}}|\d{{13,19}})(?![\w/-])"
)
_IBAN = re.compile(
    r"(?<!\w)([A-Z]{2}\d{2}(?:[ \u00a0-]?[A-Z0-9]{4}){2,7}(?:[ \u00a0-]?[A-Z0-9]{1,4})?)(?!\w)", re.IGNORECASE
)
#: What a value told by its own shape can't be without, for `Finder.may_hold`.
_SHAPE_HINT = re.compile(
    r"\d{4}[ .\u00a0\u202f\u2010\u2011-]{0,2}\d{4,6}[ .\u00a0\u202f\u2010\u2011-]{0,2}\d{4}"
    r"|(?<![A-Za-z])[A-Za-z]{2}\d{2}[ \u00a0-]?[A-Za-z0-9]{4}|[-_][A-Za-z0-9]{20}|-BEGIN |://[^\s/@:]+:[^\s/@]{3}"
    r"|eyJ[\w-]{8}|[Bb][Ee][Aa][Rr][Ee][Rr]\s|_(?i:key|token|secret|password|passwd|pwd|pass)[^A-Za-z0-9_]"
)
_QUOTED = re.compile(r"[\"'“‘`]([^\"'“”‘’`\n]{3,80})[\"'”’`]")
_DIGIT_GROUPS = re.compile(r"\d{1,40}(?:[ \u00a0-]\d{1,40}){1,7}(?![\w])")
_TOKEN = re.compile(r"[^\s,;()\[\]<>\"“”]+")
#: After a colon the whole run is the value, so a bracket or a comma inside one leaves no part of it behind.
_WHOLE_TOKEN = re.compile(r"(?:(?!</?[A-Za-z][^>\s]{0,40}>)[^\s\"“”])+")
_TAG = r"</?[A-Za-z][^<>\n]{0,60}>"
#: The marks that may stand between a word and its value and are part of neither: bold, code, a tag, a bracket.
_MARKS = rf"(?:[*_~`(\[{{]|{_TAG}){{1,6}}"
_CAPITALIZED = re.compile(r"[A-Z][\w'’-]{0,30}(?: (?:[A-Z][\w'’-]{0,30}|\d{1,12})){1,5}(?![\w-])")
_DATE_OR_TIME = re.compile(
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,4}[.-]\d{1,2}[.-]\d{1,4}|\d{1,2}[:.]\d{2}(?:[ap]m)?"
    r"|\d{1,2}(?:st|nd|rd|th|am|pm)|\d{1,4}x\d{1,4}",
    re.IGNORECASE,
)
#: Four digits with a mark in the middle are more often from one number to another ("10-15 people").
_A_RANGE = re.compile(r"\d\d ?[-\u2010-\u2015] ?\d\d")
_THREE_PARTS = re.compile(r"(\d{1,4})[.-](\d{1,2})[.-](\d{1,4})")
_NO_GAPS = str.maketrans("", "", " -\t\n\r\u00a0\u2011")
_NOT_BARE = re.compile(r"[\W_]+")
#: The value a stretch of text ends with, looked for no farther back than `_CONTEXT`.
_LAST_VALUE = re.compile(r"(?:^|(?<=[\s(\"'“‘*]))(\d+(?:[ -]\d+)+|[^\s\"“”()*]+)\Z")
_ENDS = re.compile(r"\s{0,20}(?:[.!?;,)\]\"'”’]{0,20}\s{0,20}(?:\n|$)|[.!?;)\]\"'”’]{1,20}\s|,\s)")
#: What stands between two values after one word ("4471, 8812 and 9023", or one on each line of a list).
_NEXT = re.compile(
    r"(?:\s{0,4}[,;/&|]\s{0,4}(?:and\s|or\s)?|\s{1,4}(?:and|or)\s|\s{0,4}\n|[ \t]{1,12})"
    r"\s{0,8}(?:[-*•]\s|\d{1,2}[.)]\s)?\s{0,4}"
)
#: What stands around the codes of a list and is part of none: the line's mark, number or box, the bars and rules of a
#: table, bold or code marks, and a word in brackets ("(used)").
_AROUND = re.compile(
    r"[ \t|*_`~>•,;]{1,40}|[-+]\s|\[[ xX]?\]|:?-{3,40}:?(?=[\s|]|$)|\([^()\n]{1,20}\)"
    r"|\d{1,2}(?:[.):]|\s?[-\u2013|]|(?=\s))\s{0,4}(?=[|*_`~ \t]{0,8}[A-Za-z0-9]{2})"
)
_LISTED_CODE = re.compile(r"\d{4} \d{4}(?![\w-])|[A-Za-z0-9]{1,40}(?:-[A-Za-z0-9]{1,40}){0,7}(?![\w-])")
#: How far before a word for a code the rest of its name may begin ("door" in "door PINs").
_NAMED = 30
#: The most codes one list is read for, and the most when no word says that it is one.
_MOST_CODES, _MOST_UNSURE = 200, 40
#: How many lines, and characters, may stand between "Your recovery codes" and the first line of them.
_LEAD_LINES, _LEAD = 6, 600
#: The most words of a line that is the name of a list and no sentence ("Your new recovery codes").
_HEADING = 4
#: How many letters and digits a code has that tells by itself that it is one of a list of them, and the start of an
#: order's or a flight's number that never does ("ORD12345").
_TOLD = (8, 16)
_LEADS_WITH_WORD = re.compile(r"[A-Za-z]{2,}-?\d+$")
_YEAR_ONLY = re.compile(r"\W*20\d\d\W*")
#: Beside what codes are called, whose they are and no value: an address, or a name written with capitals inside.
_WHOSE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[A-Z][a-z]+(?:[A-Z][a-z]+)+")
_SENTENCE_ENDS = re.compile(r"[.!?](?=\s|$)")
#: A password of several words, each with a capital letter ("Correct Horse Battery").
_IN_WORDS = re.compile(r"[A-Z][a-z]{2,20}(?: [A-Z][a-z]{2,20}){2,5}(?![\w-])")
#: A word or a name with a number at its end or its start ("iPhone15", "SAVE20", "1Password").
_WORD_AND_NUMBER = re.compile(
    r"[A-Za-z]?[A-Z]?[a-z]{2,}[A-Z]?[a-z]*\d{1,4}|[A-Z]{3,}\d{2}|[A-Z]{2,}20\d\d|\d{1,2}[A-Z]?[a-z]{3,}"
)
#: Where one of a list written in a line ends.
_ITEM_ENDS = re.compile(r"[\"'”’`*_)]{0,3}\s{0,4}(?:[,;/&|.\n]|\(|$|(?:and|or)\s)")
_SPACE = re.compile(r"\s")
#: The words of a phrase over several lines, each with its number or its mark.
_LISTED = re.compile(
    r"(?:\s{0,4}\d{1,2}(?:[.):]|(?=\s))\s{0,4}[A-Za-z]{2,12}[,;]?(?=\s|$)){3,24}"
    r"|(?:\s{0,4}[-*•]\s{0,4}[A-Za-z]{2,12}[,;]?(?=\s|$)){3,24}"
    r"|(?:\s{0,4}[A-Za-z]{2,12}[,;]?(?=\s|$)){3,24}"
)
#: A code that stands behind one to three letters ("K-493201").
_LETTERED = re.compile(r"[A-Za-z]{1,3}-\d{4,10}")


@dataclass(frozen=True)
class Secret:
    """One value found: where it stands in the text, the value itself, and the word that marked it (None when its own
    shape did). `about` holds the other words it was named with ("studio" in "the studio's alarm code", "side" and
    "door" in "the code for the side door"), and `shape` says which shape gave it away: card, iban, key or link.
    `called` is how it was named there, as it was written ("studio's alarm code"), and `new` whether it was said to
    take the place of the one before it. `marked`: the person said themselves that it is one, under the name `called`;
    `past` that it is an earlier one, and `beside` holds the texts they marked it in."""

    start: int
    end: int
    value: str
    label: str | None = None
    about: frozenset[str] = frozenset()
    shape: str | None = None
    called: str = field(default="", compare=False)
    new: bool = field(default=False, compare=False)
    marked: bool = field(default=False, compare=False)
    past: bool = field(default=False, compare=False)
    beside: frozenset[str] = field(default=frozenset(), compare=False)


def bare(value: str) -> str:
    """A value with only its letters and digits, so one written with spaces or hyphens is the same one."""
    return _NOT_BARE.sub("", value).casefold()


def _checked_card(digits: str) -> bool:
    """Whether a run of digits is a payment card's: a length and a first number the card networks use, and the check
    digit."""
    n, first = len(digits), digits
    known = (
        (first[0] == "4" and n in (13, 16, 19))
        or (n == 16 and (51 <= int(first[:2]) <= 55 or 2221 <= int(first[:4]) <= 2720))
        or (n == 15 and first[:2] in ("34", "37"))
        or (n in (16, 19) and (first[:4] == "6011" or first[:2] == "65" or 3528 <= int(first[:4]) <= 3589))
        or (n == 14 and first[:2] in ("30", "36", "38"))
    )
    if not known or len(set(digits)) < 2:
        return False
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(map(int, reversed(digits))))
    return total % 10 == 0


#: The countries that have international account numbers, by how long theirs are. The check digits alone let one made-up
#: id in a hundred through, and an id has to reach the workspace's files as it is.
_IBAN_LENGTHS = {
    15: "no",
    16: "be",
    18: "dk fi fk fo gl nl sd",
    19: "mk si",
    20: "at ba ee kz lt lu mn xk",
    21: "ch hr li lv",
    22: "bg bh cr de gb ge ie me rs va",
    23: "ae gi il iq om so tl",
    24: "ad cz es md pk ro sa se sk tn vg",
    25: "ao cv gw ly mz pt st",
    26: "dz ir is tr",
    27: "bi cf cg cm dj fr ga gq gr it km mc mg mr sm td",
    28: "al az bf bj by ci cy do gt hn hu lb ma ml ne ni pl sn sv tg",
    29: "br eg ps qa ua",
    30: "jo kw mu ye",
    31: "mt sc",
    32: "lc",
    33: "ru",
}
_IBAN_LENGTH = {country: length for length, countries in _IBAN_LENGTHS.items() for country in countries.split()}
#: An id a program made, in its usual five groups; no account number is written that way.
_MADE_ID = re.compile(r"(?<![\w-])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![\w-])", re.IGNORECASE)


def _checked_iban(text: str) -> bool:
    """Whether a text is an international account number: a country that has them, its length, and the check digits."""
    plain = bare(text)
    if _IBAN_LENGTH.get(plain[:2]) != len(plain):
        return False
    moved = plain[4:] + plain[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def _any(words: Iterable[str]) -> str:
    """The words as one group of a pattern, the longest first, with any space or hyphen between the parts of one."""
    parts = sorted({w.strip().casefold() for w in words if w.strip()}, key=len, reverse=True)
    return "|".join(re.escape(p).replace(r"\ ", r"[\s-]{1,20}").replace(r"\-", r"[\s-]?") for p in parts) or r"(?!)"


_DIGIT = re.compile(r"\d")
_MARK_INSIDE = re.compile(r"[!@#$%^&*_+=~]")


def _a_date(token: str) -> bool:
    """Whether a token is a date or a time: three numbers are one only when they can be a day, a month and a year."""
    if _DATE_OR_TIME.fullmatch(token) is None:
        return False
    parts = _THREE_PARTS.fullmatch(token)
    if parts is None:
        return True
    first, second, third = map(int, parts.groups())
    return (first <= 31 and second <= 12) or (first <= 12 and second <= 31) or (second <= 12 and third <= 31)


def strong(token: str) -> bool:
    """Whether a token reads as a value by itself: it holds a digit, a mark inside it, or letters in mixed case."""
    if (
        (len(bare(token[:_GLANCE])) < _LEAST and len(bare(token)) < _LEAST)
        or _a_date(token)
        or id_words.ID.fullmatch(token)
    ):
        return False
    if _DIGIT.search(token) or _MARK_INSIDE.search(token, 1, len(token) - 1):
        return True
    return len(token) >= 6 and token[1:] != token[1:].lower() and token != token.upper()


def _together(text: str) -> str:
    """Words run together, as a value written out as JSON or with other spacing holds them too."""
    return text.casefold().replace("\\n", "").translate(_NO_GAPS)


class Finder:
    """The words of one language made ready to look for secrets with."""

    def __init__(self, words: dict[str, tuple[str, ...]], digits: Iterable[tuple[str, int]] = ()):
        self.words = words
        #: The words a digit is said with ("seven three one").
        self._digits = tuple(sorted((w, n) for w, n in digits if 0 <= n <= 9))
        links, places, leads = (_any(words[n]) for n in ("link_words", "place_words", "lead_words"))
        gaps, yours = _any(words["gap_words"]), _any(words["your_words"])
        self._plain = {w.casefold() for w in words["plain_values"]}
        self._phrases = re.compile(rf"(?<!\w)(?:{_any(words['phrase_labels'])})(?!\w)", re.IGNORECASE)
        # A word that marks a value may itself be bold, quoted or in a tag, and so may the value.
        closed = rf"(?:[*_~`\"')\]]|{_TAG}){{0,6}}"
        start = r"(?<![^\W_])(?<!-)"
        joined = (
            rf"(?P<many>s|'s)?{closed}(?:\s{{0,20}}\([^)\n]{{0,40}}\))?(?P<link>"
            rf"(?:\s{{1,20}}(?:{places})\s{{1,20}}(?P<place>[^.:;=|!?\n]{{1,60}}?))?(?:\s{{1,20}}(?:{gaps}))?"
            rf"(?:\s{{0,20}}(?:[-=]>|[:=|;\u2192\u2013\u2014]|-(?=\s))\s{{0,20}}{closed}\s{{0,20}}(?:(?:{links})\s{{1,20}})?"
            rf"|\s{{1,20}}(?:{links})(?!\w)\s{{0,20}}:?\s{{0,20}})(?:{_MARKS}\s{{0,4}})?"
            rf"|(?:\s{{1,20}}(?:{gaps}))?\s{{1,20}})"
        )

        def after(names: Iterable[str], mark: str = "") -> re.Pattern[str]:
            return re.compile(rf"{start}(?P<label>{_any(names)}){mark}{joined}(?=\S)", re.IGNORECASE)

        def before(names: Iterable[str]) -> re.Pattern[str]:
            return re.compile(
                rf"(?<!\s)\s{{1,20}}(?:{links}|as|for)\s{{1,20}}(?:{leads})\s{{1,20}}"
                rf"(?P<named>(?:[\w'’&.-]{{1,40}}\s{{1,20}}){{0,2}}?)(?P<label>{_any(names)})(?!\w)",
                re.IGNORECASE,
            )

        labels = [*words["labels"], *words["phrase_labels"]]
        codes, places_of = words["code_labels"], words["place_labels"]
        self._after, self._before = after(labels), before(labels)
        self._account = after(words["account_labels"], r"(?:\.|\s{0,4}#)?")
        self._code_after, self._code_before = after(codes), before(codes)
        # The name of several that ends its sentence, with the list under it ("Here are your recovery codes.").
        self._closed = re.compile(rf"{start}(?P<label>{_any(labels)})(?P<many>s){closed}[.!,;](?=\s)", re.IGNORECASE)
        self._lists = re.compile(rf"(?<!\w)(?:{_any(words['list_words'])})(?!\w)", re.IGNORECASE)
        self._always_lists = re.compile(rf"(?<!\w)(?:{_any(words['list_labels'])})\Z", re.IGNORECASE)
        self._your_before = re.compile(
            rf"(?<!\s)(?:\s{{0,20}}[-:|\u2013\u2014]\s{{0,20}}|\s{{1,20}}(?:{links}|as)\s{{1,20}})(?:{yours})\s{{1,20}}"
            rf"(?P<named>(?:[\w'’&.-]{{1,40}}\s{{1,20}}){{0,2}}?)(?P<label>{_any(codes)})(?!\w)",
            re.IGNORECASE,
        )
        self._yours = {w.casefold() for w in words["your_words"]}
        self._says_new = re.compile(
            rf"(?<!\w)(?:{_any(words['newer_words'])})(?!\w)(?:[^.!?;,\n]{{0,60}}?(?:[:=]|(?<!\w)(?:{links})(?!\w)))?"
            r"[\s*_`\"'\u201c\u2018(]{0,6}\Z",
            re.IGNORECASE,
        )
        self._earlier = {w.casefold() for w in words["earlier_words"]}
        self._short = re.compile(
            rf"{start}(?P<label>{_any(words['short_labels'])}){closed}\s{{0,4}}[:=]{closed}\s{{0,20}}(?:{_MARKS}\s{{0,4}})?(?=\S)",
            re.IGNORECASE,
        )
        self._pair = re.compile(
            rf"{start}(?P<label>{_any(words['pair_labels'])}){closed}\s{{0,4}}[:=]{closed}\s{{0,20}}"
            r"[^\s/|,;:][^\n/|,;:]{0,40}\s{0,4}[/|]\s{0,4}(?=[^\s/])",
            re.IGNORECASE,
        )
        number = r"\d{1,10}(?:[ \u00a0-]\d{1,10}){0,5}(?![\w-])"
        self._place = re.compile(
            rf"{start}(?P<label>{_any(words['lock_labels'])}){closed}(?:\s{{0,4}}[:=]|\s{{1,20}}(?:{links})(?=\s))"
            rf"{closed}\s{{0,20}}(?P<value>{number})",
            re.IGNORECASE,
        )
        self._place_name = re.compile(rf"(?<!\w)(?:{_any(places_of)})\W{{0,4}}\Z", re.IGNORECASE)
        self._entry = re.compile(
            rf"(?<!\w)(?:{_any(words['use_words'])})\s{{1,20}}(?:(?:{leads}|{_any(codes)})\s{{1,20}}){{0,2}}"
            rf"(?P<value>(?:[A-Z]{{1,3}}-)?{number})\s{{1,20}}(?:{places}|when|and)\s{{1,20}}(?:{_any(words['entry_words'])})(?!\w)",
            re.IGNORECASE,
        )
        self._entry_with = re.compile(
            rf"(?<!\w)(?:{_any(words['entry_words'])})\s{{1,20}}(?:{_any(words['use_words'])})\s{{1,20}}"
            rf"(?:(?:{leads}|{_any(codes)})\s{{1,20}}){{0,2}}(?P<value>(?:[A-Z]{{1,3}}-)?{number})",
            re.IGNORECASE,
        )
        # "Enter this code: 493201", and "Use this code to sign in" with the code under it.
        self._entry_code = re.compile(
            rf"(?<!\w)(?:{_any(words['use_words'])})\s{{1,20}}(?:{leads})\s{{1,20}}(?:{_any(codes)})(?!\w)"
            rf"(?:[^\S\n]{{1,20}}(?:{places}|when|and)[^\S\n]{{1,20}}[^\n:.]{{1,60}}?)?{closed}"
            rf"(?:[^\S\n]{{0,20}}[:=]|[^\S\n]{{0,20}}\.?\n){closed}\s{{0,20}}(?:{_MARKS}\s{{0,4}})?"
            rf"(?P<value>(?:[A-Z]{{1,3}}-)?{number})",
            re.IGNORECASE,
        )
        self._this_is = re.compile(
            rf"(?<!\w)(?:{links})\s{{1,20}}(?:{yours})\s{{1,20}}(?:[\w'’&-]{{1,40}}\s{{1,20}}){{0,2}}\Z", re.I
        )
        self._right_after_use = re.compile(
            rf"(?<!\w)(?:{_any(words['use_words'])})\s{{1,20}}(?:(?:{leads})\s{{1,20}})?[\"'“‘(*_`]{{0,4}}\Z",
            re.IGNORECASE,
        )
        #: Any word that says a password or a code is being talked about, for a value that is only a plain word.
        self._talked_of = re.compile(
            rf"(?<!\w)(?:{
                _any(
                    [
                        *words['labels'],
                        *words['phrase_labels'],
                        *words['code_labels'],
                        *words['short_labels'],
                        *words['pair_labels'],
                        *words['lock_labels'],
                    ]
                )
            })s?(?!\w)",
            re.IGNORECASE,
        )
        #: Those of them that hardly mean anything else, for a text nobody is asked about.
        self._named_outright = re.compile(
            rf"(?<!\w)(?:{_any([*words['labels'], *words['phrase_labels'], *words['code_labels']])})s?(?!\w)",
            re.IGNORECASE,
        )
        beside = _any([*words["short_labels"], *words["pair_labels"], *words["lock_labels"]])
        #: The end of a line up to a value it gives: "Laptop pw ", "Combination: ", "Netflix login: guest / ".
        self._gives = re.compile(
            rf"(?<!\w)(?:(?:{_any(words['short_labels'])})[^\S\n]{{1,4}}|(?:{beside})s?[^\S\n]{{0,4}}[:=/,]"
            rf"[^\S\n]{{0,4}}(?:[^\s/|,]{{1,60}}[^\S\n]{{0,4}}[/|,][^\S\n]{{0,4}})?)[\"'\u2018\u201c(*_`]{{0,4}}\Z",
            re.IGNORECASE,
        )
        self._names_one = re.compile(
            rf"(?<![\w-])(?:{
                _any([*labels, *words['account_labels'], *codes, *words['short_labels'], *words['key_names']])
            })(?![\w-])",
            re.IGNORECASE,
        )
        # What may stand between a name and its value when one is said to be the other ("password for the wifi is").
        nouns = r"(?:[\w'’&-]{1,40}\s{1,20}){1,3}?"
        marks = rf"(?:[*_~`\"'“”‘’(\[]|{_TAG}|\s){{0,8}}"
        self._says_is = re.compile(
            rf"(?:['’]s)?{marks}(?:(?:{places})\s{{1,20}}{nouns})?(?:(?:{gaps})\s{{1,20}})?"
            rf"(?:[-=]>|[:=|\u2192\u2013\u2014-]|(?:{links})(?!\w))?{marks}(?:(?:{gaps}|{leads})\s{{1,20}})?{marks}",
            re.IGNORECASE,
        )
        self._is_said = re.compile(
            rf"{marks}(?:(?:{links}|as|for|['’]s)\s{{1,20}})(?:(?:{gaps})\s{{1,20}})?(?:(?:{leads})\s{{1,20}})?"
            rf"(?P<named>(?:[\w'’&.-]{{1,40}}\s{{1,20}}){{0,3}}?)",
            re.IGNORECASE,
        )
        self._opened = {w.casefold() for w in (*words["lock_labels"], *words["place_labels"])}
        self._on_map = re.compile(rf"\s{{1,20}}(?:{_any(words['map_words'])})(?!\w)", re.IGNORECASE)
        self._context = re.compile(rf"(?<!\w)(?:{_any(words['code_context_words'])})(?!\w)", re.IGNORECASE)
        numbers = _any(words["number_words"])
        self._numbered = re.compile(
            rf"(?<!\w)(?:{numbers})s?(?:\s{{1,4}}(?:number|no|num|nr|id|code))?[.:#]{{0,2}}\s{{0,4}}(?:(?:{links})\s{{1,4}})?[(#]?\Z",
            re.IGNORECASE,
        )
        self._numbers = re.compile(rf"(?<!\w)(?:{_any(words['number_words'])})s?(?!\w)", re.IGNORECASE)
        self._ordinary = {w.casefold() for w in (*words["plain_code_words"], *words["number_words"])}
        starts = "|".join(re.escape(w) for w in sorted(words["key_starts"], key=len, reverse=True)) or r"(?!)"
        self._keys = re.compile(rf"(?<![\w-])(?:{starts})[\w.-]{{15,}}[\w-]")
        self._links = re.compile(
            rf"[?&#;](?P<name>{_any(words['link_names'])})=(?P<value>[^&#\s\"'<>)\]]+)", re.IGNORECASE
        )
        self._any_length = {w.casefold() for w in (*labels, *words["short_labels"])}
        named = [*labels, *words["account_labels"]]
        self._any_label = re.compile(rf"(?<![^\W_])(?:{_any(named)})s?(?!\w)", re.IGNORECASE)
        self._stops = re.compile(
            rf"(?:{links}|{places}|{leads}|{_any(words['give_words'])}|{_any(words['draft_words'])}|and|or|with|that)",
            re.IGNORECASE,
        )
        self._leads = re.compile(rf"(?:{leads})", re.IGNORECASE)
        beside = [*codes, *words["lock_labels"], *words["short_labels"], *words["pair_labels"], *places_of]
        #: The words as a stored text would hold them, for finding the records worth reading.
        self.marks = tuple({w.casefold() for w in (*named, *beside)} | {w.casefold().replace("-", " ") for w in named})
        together = {_together(w) for w in [*named, *beside]}
        least = [re.escape(w) for w in together if w and not any(o and o in w for o in together if o != w)]
        used = "|".join(re.escape(_together(w)) for w in words["use_words"]) or r"(?!)"
        self._hints = re.compile("|".join([*least, rf"(?:{used})[a-z]{{0,20}}\d{{4}}"]))

    # ---- a value known already, with no word beside it

    def alone(
        self,
        text: str,
        values: Iterable[Secret],
        *,
        said: bool = False,
        around: str | None = None,
        asked: bool = False,
    ) -> Iterator[Secret]:
        """The known values a text holds as whole words, however their parts are joined there ("90 417", "90-417"). A
        value that is a plain word, a year or very short says nothing on its own, so it counts only after words such as
        "use" and "enter", as does one written with a comma or as a date would be; where its line names a password or a
        code ("sunflower is the wifi password"); or anywhere with `said`, for words already known to be about it.

        `around` is everything a text goes out with, for a look the person is asked about: there a word about signing in
        or a lock anywhere in it counts, and a name with the value beside it ("Home / sunflower"). A year in a day
        written in numbers is no value anywhere. A value the person marked has rules of its own (`_marked`); `asked`
        says the person is shown the text before it goes, where one counts however it stands."""
        plain = ""
        talked = None
        for known in values:
            value = bare(known.value)
            if not value:
                continue
            if known.marked and not said:
                plain = plain or bare(text)
                yield from self._marked(text, plain, known, value, asked=asked)
                continue
            plain = plain or bare(text)
            if value not in plain:
                continue
            pattern, weak = _known_as(known.value)
            told_by = None
            for found in pattern.finditer(text):
                if not said and (weak or _odd(found.group(), known.value)):
                    if _in_a_day(text, found):
                        continue
                    before = text[max(0, found.start() - 60) : found.start()]
                    if self._right_after_use.search(before) is None:
                        if not weak:
                            continue
                        if around is not None and told_by is None:
                            if talked is None:
                                talked = {bare(m.group()) for m in self._talked_of.finditer(around)}
                            told_by = bool(talked - {value}) or _holds(around, known.label)
                        if not told_by and not self._told(text, found, known, wide=around is not None):
                            continue
                yield Secret(*found.span(), found.group(), known.label, known.about, known.shape, known.called)

    def _marked(self, text: str, plain: str, known: Secret, value: str, *, asked: bool) -> Iterator[Secret]:
        """Where a text holds a value the person marked. Where they are `asked`, anywhere it stands as words of its own,
        in any letter case and with anything between its letters. Elsewhere a value of several words, a long number or
        one with letters and digits counts as it stands; an everyday word, a year or a number of up to four digits only
        where the text is about it, for "See you Monday" is no password. `plain` is the text's letters and digits."""
        spelled = self._digits if asked and value.isdigit() else ()
        if value not in plain:
            tagged = asked and "<" in text and value in bare(_ANY_TAG.sub("", text))
            if not tagged and not (spelled and any(w in text.casefold() for w, n in spelled if str(n) in value)):
                return
        if asked:
            for found in _however_written(known.value, spelled).finditer(text):
                if not _in_a_day(text, found):
                    yield replace(known, start=found.start(), end=found.end())
            return
        pattern, weak = _known_as(known.value)
        weak = (weak and len(_words_in(known.value)) < 2) or (value.isdigit() and len(value) <= _SHORT_NUMBER)
        if text in known.beside:
            weak, pattern = False, _however_written(known.value)
        for found in pattern.finditer(text):
            if weak and (
                _in_a_day(text, found)
                or not (self._about(text, found, known) or self._given(text, *found.span(), known))
            ):
                continue
            if not weak and _odd(found.group(), known.value) and text not in known.beside:
                continue
            yield replace(known, start=found.start(), end=found.end(), value=found.group())

    def _about(self, text: str, found: re.Match[str], known: Secret) -> bool:
        """Whether what is said where a marked everyday word or short number stands is said of the password itself: it
        gives the name the person gave it, it says "password" or "code" and that this is it, or it names what this one
        opens ("1987 opens the gate"), and not only that both words stand somewhere near each other."""
        start, stop = found.span()
        if text[max(0, start - 1) : start] in ("$", "\u20ac", "\u00a3"):
            return False
        near = max(0, start - _CONTEXT)
        begin = max((m.end() for m in _SAID_ENDS.finditer(text, near, start)), default=near)
        ends = _SAID_ENDS.search(text, stop, min(len(text), stop + _CONTEXT))
        end = ends.start() if ends is not None else min(len(text), stop + _CONTEXT)
        before, after = text[begin:start], text[stop:end]
        named = self.words_of(known.called)
        said = self.words_of(f"{before} {after}")
        if named <= said and len(named) > 1:
            return True
        if any(w in said and w in self._opened for w in named):
            return True
        headed = _HEADED.match(before)
        if headed is not None and (of := self.words_of(headed.group(1))) and of <= named:
            return True
        own = re.compile(rf"(?<!\w)(?:{re.escape(known.called)})(?!\w)", re.IGNORECASE)
        number = bare(known.value).isdigit()
        for pattern in (own, self._named_outright):
            for name in pattern.finditer(before):
                if self._says_is.fullmatch(before[name.end() :]) and self._this_one(before, name, named, number):
                    return True
            for name in pattern.finditer(after):
                lead = self._is_said.fullmatch(after[: name.start()])
                if lead is not None and self._this_one(lead["named"], None, named, number):
                    return True
        return False

    def _this_one(self, before: str, name: re.Match[str] | None, named: frozenset[str], number: bool) -> bool:
        """Whether a "code" with a number beside it may be the marked one: "zip code" and "project code" are others."""
        which = self.words_of(before) if name is None else self._named(before, name.start())
        if which & self._ordinary:
            return False
        own = self.words_of(name.group()) if name is not None else frozenset[str]()
        others = (which | own) - {w.casefold() for w in self.words["code_labels"]} - self._earlier
        return not number or not others or bool(others & named)

    def _told(self, text: str, found: re.Match[str], known: Secret, *, wide: bool) -> bool:
        """Whether the line a plain word, a year or a short number stands in names a password or a code, or what this
        one opens; and with `wide`, whether it is the second half of a name and its password."""
        start, stop = found.span()
        if text[max(0, start - 1) : start] in ("$", "\u20ac", "\u00a3"):
            return False
        begin = max(text.rfind("\n", 0, start) + 1, start - _CONTEXT)
        end = text.find("\n", stop, stop + _CONTEXT)
        end = min(len(text), stop + _CONTEXT) if end < 0 else end
        before, after = text[begin:start], text[stop:end]
        if wide and _PAIRED.search(before) and not after.strip(" \t\r.,;*_`\"')"):
            return True
        if self._given(text, start, stop, known):
            return True
        line = f"{before} {after}"
        mine = known.about | self.words_of(known.label or "")
        if any(w in mine and (wide or w in self._opened) for w in self.words_of(line)):
            return True
        value = bare(known.value)
        for named in self._named_outright.finditer(line):
            words = line[: named.start()].split()
            if bare(named.group()) != value and not (words and words[-1].casefold().strip("\"'(") in self._ordinary):
                return True
        return False

    def _given(self, text: str, start: int, stop: int, known: Secret) -> bool:
        """Whether a line that ends with a plain word, a year or a short number gives it as a password: right after a
        word for one ("pw coffee", "Login: guest / sunflower"), after its own name ("Netflix: spring"), after a question
        for one, or alone under a line that ends with such a word."""
        begin = max(text.rfind("\n", 0, start) + 1, start - _CONTEXT)
        end = text.find("\n", stop, stop + _CONTEXT)
        if text[stop : end if end >= 0 else stop + _CONTEXT].strip(" \t\r.,;!*_`\"')"):
            return False
        above, before = text[max(0, begin - _CONTEXT) : begin], text[begin:start]
        if self._gives.search(before) is not None:
            return True
        lead = before.strip(" \t>*_`\"'(-\u2022")
        if not lead:
            last = above.rstrip().rsplit("\n", 1)[-1][-_CONTEXT:].rstrip(" \t:=.*_`")
            return any(m.end() == len(last) for m in self._named_outright.finditer(last))
        if (asks := lead.rfind("?")) >= 0 and not lead[asks:].strip("? "):
            return self._named_outright.search(lead) is not None
        for named in self._named_outright.finditer(lead):
            if _ONCE_MORE.fullmatch(lead[named.end() :]):
                return True
        name = self.words_of(lead[:-1]) if lead[-1] in ":=" else frozenset[str]()
        return bool(name) and name <= known.about | self.words_of(known.called)

    # ---- a value beside a word that marks it

    def _value_at(
        self, text: str, at: int, end: int, *, linked: bool, phrase: bool, colon: bool, words: bool = False
    ) -> tuple[int, int] | None:
        """The value that begins where a label's words end. `linked`: a word or a colon says the value follows. `end` is
        where the unbroken run it starts in ends. `words`: it may be several words, each with a capital letter."""
        if linked and (quoted := _QUOTED.match(text, at)) is not None:
            return quoted.span(1)
        if phrase and colon and (listed := _LISTED.match(text, at)) is not None and "\n" in listed.group():
            return listed.span()
        if (groups := _DIGIT_GROUPS.match(text, at)) is not None:
            triple = _THREE_PARTS.fullmatch(groups.group()) is not None
            if not _a_date(groups.group()) or (linked and triple and len(groups.group()) <= 8):
                return groups.span()
        judged = min(end, at + _JUDGED)
        found = (_WHOLE_TOKEN if colon else _TOKEN).match(text, at, judged)
        if found is None:
            return None
        token = found.group().rstrip(".:'’`*~,;")
        while token and token[-1] in ")]}>" and token.count(token[-1]) > token.count("([{<"[")]}>".index(token[-1])]):
            token = token[:-1].rstrip(".:'’`*~,;")
        if (number := token.rstrip("?!")).isdigit():
            token = number  # "is it still 4471?": the mark is the sentence's
        if not token:
            return None
        if strong(token):
            return (at, end) if found.end() == judged < end else (at, at + len(token))
        if not linked or found.end() == judged < end:
            return None
        if phrase and colon:
            line = re.compile(r"[^\n.;]{1,400}").match(text, at)
            if line is not None and 3 <= len(line.group().split()) <= 24:
                return at, line.end()
        if words and (phrase_of := _IN_WORDS.match(text, at)) is not None and _ENDS.match(text, phrase_of.end()):
            return phrase_of.span()
        if token.casefold() in self._plain:
            return None
        several = _CAPITALIZED.match(text, at)
        if several is not None and any(c.isdigit() for c in several.group()) and _ENDS.match(text, several.end()):
            return several.span()
        full_stop = text[at + len(token) : at + len(token) + 1] == "."
        whole = full_stop or _ENDS.match(text, at + len(token)) is not None
        if whole and len(token) >= 4 and token.isalnum():
            return at, at + len(token)
        return None

    def _named(self, text: str, start: int) -> frozenset[str]:
        """The other words right before a label ("the studio's", "shared mailbox"), up to the word that opens it."""
        return self.words_of(" ".join(self.before(text, start)[0]))

    def before(self, text: str, start: int) -> tuple[list[str], bool]:
        """The words right before a label as they are written, up to the word that opens it, and whether that one is
        there ("the", "my"), so that all the words after it are part of the name."""
        found: list[str] = []
        line = text[max(0, start - _CONTEXT) : start]
        for word in reversed(re.split(r"[\n.,;:!?()/|\"“”]", line)[-1].split()[-4:]):
            if self._stops.fullmatch(word) is not None:
                return found[::-1], self._leads.fullmatch(word) is not None
            found.append(word)
        return found[::-1], False

    def _called(self, text: str, found: re.Match[str]) -> str:
        """How a value is named where it stands: the words before its label, the label, and what it is for."""
        begun, end = found.start("label"), found.end("place") if found.groupdict().get("place") else found.end("label")
        words, led = self.before(text, begun)
        near = max(0, begun - _CONTEXT)
        line = text.rfind("\n", near, begun) + 1
        whole = led or ((line or not near) and text[line:begun].split() == words)
        return " ".join([*(words if whole else ()), *text[begun:end].split()])

    def is_earlier(self, secret: Secret) -> bool:
        """Whether a value is named as another than the one kept now ("the old alarm code")."""
        return secret.past or bool(self._earlier & secret.about)

    def is_new(self, text: str, secret: Secret) -> bool:
        """Whether a text says that the value found in it takes the place of the one before it ("changed to 4471")."""
        before = text[max(0, secret.start - _CONTEXT) : secret.start]
        return not self.is_earlier(secret) and self._says_new.search(before) is not None

    def names_a_secret(self, name: str) -> bool:
        """Whether a name says itself that it is a password or a code ("wifi password")."""
        return self._names_one.search(name) is not None

    def leads(self, word: str) -> bool:
        """Whether a word only opens a name ("the", "my")."""
        return self._leads.fullmatch(word) is not None

    def names_given(self, name: str) -> list[tuple[str, frozenset[str]]]:
        """What a name the person gave a value ("wifi password", "the code for the side door", "Netflix") is as a word
        for one and the words that say which. A name with no such word goes with each of them, for they may ask for
        "the Netflix password" or "the Netflix code"."""
        found = [*self._names_one.finditer(name)]
        if found:
            last = found[-1]
            rest = f"{name[: last.start()]} {name[last.end() :]}"
            places = {w.casefold() for w in self.words["place_words"]}
            return [(last.group().casefold(), self.words_of(rest) - places)]
        single = [w for n in ("labels", "code_labels") for w in self.words[n] if w.isalpha()]
        return [(w.casefold(), self.words_of(name)) for w in dict.fromkeys(single)]

    def words_of(self, text: str) -> frozenset[str]:
        """The words that say which one is meant, each written one way: without the plain ones ("the", "new")."""
        plain = (re.sub(r"['’]s?$", "", w.strip("*_~`'’.,:;()")) for w in text.casefold().replace("-", "").split())
        return frozenset(w for w in plain if w and self._leads.fullmatch(w) is None)

    def _labelled(self, text: str, pattern: re.Pattern[str]) -> Iterable[tuple[Secret, re.Match[str]]]:
        taken, runs, lines = 0, _Runs(text), _Lines(text)
        for found in pattern.finditer(text):
            at = found.end()
            if found.start() < taken:
                continue  # this word is part of a value already taken
            link, many = found["link"], (found["many"] or "").casefold() == "s"
            if many and (listed := self._codes_below(lines, found, at)):
                label, about = found["label"].casefold(), self._named(text, found.start())
                if about & self._ordinary:
                    continue
                for a, b in listed:
                    yield Secret(a, b, text[a:b], label, about), found
                taken = listed[-1][1]
                continue
            linked = bool(link.strip())
            how = {
                "linked": linked,
                "phrase": self._phrases.fullmatch(found["label"]) is not None,
                "colon": any(c in link for c in ":=|"),
                "words": pattern is self._after,
            }
            if many and (bullet := re.compile(r"(?:[-*•]|\d{1,2}[.)])\s{1,4}").match(text, at)) is not None:
                at = bullet.end()
            span = self._value_at(text, at, runs.end(at), **how)
            if span is None or (not linked and not self._stands_alone(text, span)):
                continue
            label, about = found["label"].casefold(), self._named(text, found.start())
            if not linked and about & self._ordinary:
                continue
            about |= self.words_of(found["place"] or "")
            called = self._called(text, found)
            while span is not None:
                yield Secret(*span, text[slice(*span)], label, about, called=called), found
                taken = span[1]
                span = self._next(text, span, runs) if many else None

    def _under(self, text: str) -> Iterable[Secret]:
        """The codes on the lines under a sentence that ends with what they are called."""
        lines = _Lines(text)
        for found in self._closed.finditer(text):
            if (about := self._named(text, found.start())) & self._ordinary:
                continue
            for a, b in self._codes_below(lines, found, found.end()):
                yield Secret(a, b, text[a:b], found["label"].casefold(), about)

    def _introduces(self, text: str, begun: int, named: int, end: int) -> bool:
        """Whether several codes follow what they are called: always for a name that hardly means anything else ("backup
        codes"), else when the words around it say so: a colon after it, a word such as "here are" or "keep" in its
        sentence or in the rest of its line, or a line that is little more than the name."""
        if self._always_lists.search(text[max(0, begun - _NAMED) : named]) is not None:
            return True
        head = re.split(r"[\n.!?]", text[max(0, begun - _CONTEXT) : begun])[-1]
        rest = text[end : end + _LEAD].split("\n", 1)[0]
        if rest.lstrip(" *_`\"')]").startswith(":") or self._lists.search(f"{head} {rest}") is not None:
            return True
        if any(c.isalnum() or c in ".!?" for c in rest):
            return False
        whole = text[begun - len(head) : end].split()
        return sum(any(c.isalnum() for c in w) for w in whole) <= _HEADING

    def _codes_below(self, read: _Lines, found: re.Match[str], at: int) -> list[tuple[int, int]]:
        """The codes of a list beside or under what names it ("Keep these backup codes safe", then each on its line, in
        two columns, in a table or as boxes to tick), up to the first line that is more than codes. Codes of one list
        differ in kind, one with only letters beside one with digits, so a code is one of it when it is as long, with
        its marks in the same places; one of another length has to mix letters and digits on the very next line, and
        after an empty line one of another kind counts only when more of the list follows. Empty when there are fewer
        than two.

        Numbers and flights stand on lines of their own as well, so a sentence that only speaks of passwords starts no
        list: unless its words say that one follows, and no other sentence or heading stands in between, the codes
        have to be of a kind nothing else is. `found` is the word for them, and `at` where the first of them may
        stand."""
        text, begun, start = read.text, found.start(), found.end("many")
        begin = text.find("\n", start, start + _LEAD + 1)
        if begin < 0:
            if len(text) - start > _LEAD:
                return []
            begin = len(text)
        alone = begin == len(text)
        beside = text[at:begin].rstrip("\r") if at < begin else ""
        first = _SENTENCE_ENDS.split(beside, maxsplit=1)[0]
        dated = not alone and _YEAR_ONLY.fullmatch(first) is not None  # "Backup codes 2026" is a heading
        if not dated and _DIGIT.search(first) is not None and (places := _codes_in(first)):
            if len(first) < len(beside.rstrip(" .")):
                spans = [(at + a, at + b) for a, b in places]  # the sentence goes on after them: they are all of it
                return spans if len(spans) > 1 and "," in first else []
            if alone and "," not in first and ";" not in first:
                return []  # numbers with only spaces between them may be one value
            begin = at - 1  # the first ones stand beside the word
        elif not dated and any(strong(v) for w in beside.split() if not _WHOSE.fullmatch(v := w.strip("*_`()[].,;:"))):
            return []
        sure = self._introduces(text, begun, found.end("label"), start)
        key = (begin, sure)
        if at > begin and key in read.none_below:
            return []  # another word of the same line was asked already
        listed = self._list_from(read, begin + 1, start, sure)
        if not listed and at > begin:
            read.none_below.add(key)
        return listed

    def _list_from(self, read: _Lines, at: int, start: int, sure: bool) -> list[tuple[int, int]]:
        """The codes of the list whose first line may start at `at`, for `_codes_below`."""
        text = read.text
        spans: list[tuple[int, int]] = []
        waiting: list[tuple[int, int]] = []  # of another kind, after an empty line: codes when more of the list follows
        ahead: list[
            tuple[int, int]
        ] = []  # of only letters, before the first with a digit: codes when that one is alike
        shapes: set[str] = set()
        cases: set[bool] = set()
        lines, apart = 0, False
        while at < len(text) and len(spans) < (_MOST_CODES if sure else _MOST_UNSURE):
            line, places, end = read.at(at)
            codes = [(at + a, at + b) for a, b in places or []]
            if not spans and not any(c.isdigit() for a, b in codes for c in text[a:b]):
                lines += 1
                if lines > _LEAD_LINES or at - start > _LEAD:
                    return []  # too far from the word
                if places is None:
                    said = self._lists.search(line) is not None
                    if line.rstrip(" *_").endswith(":") and not said:
                        return []  # under the heading of something else
                    sure = sure and said and not line.rstrip(" *_").endswith(":")
                if any(text[a:b].istitle() for a, b in codes):
                    sure, codes = False, []  # a heading of one word ("Flights")
                ahead = [*ahead, *codes] if codes else []
            elif places is None:
                break
            elif not codes:
                apart = apart or not line.strip()
            else:
                if not spans:
                    shapes = {_shape(text[a:b]) for a, b in codes}
                    spans = [s for s in ahead if _shape(text[slice(*s)]) in shapes]
                    sure = sure and len(spans) == len(ahead)
                    cases = _case_of("".join(text[slice(*s)] for s in spans))
                for a, b in codes:
                    new = text[a:b]
                    alike = _shape(new) in shapes
                    same_case = alike and _case_of(new) <= cases
                    worded = spans and _WORD_AND_NUMBER.fullmatch(new) is not None and not same_case
                    other = _is_coded(new) and not apart and (not spans or strong(new))
                    if worded or (new.isalpha() and new.istitle()) or not (alike or other):
                        return self._a_list(text, spans, sure)
                    if apart and spans and not _is_coded(new) and any(_is_coded(text[slice(*s)]) for s in spans):
                        waiting.append((a, b))
                        continue
                    shapes.add(_shape(new))
                    cases |= _case_of(new)
                    spans += [*waiting, (a, b)]
                    waiting = []
                apart = apart and bool(waiting)
            at = end + 1
        return self._a_list(text, spans, sure)

    @staticmethod
    def _a_list(text: str, spans: list[tuple[int, int]], sure: bool) -> list[tuple[int, int]]:
        """The codes of a list when there are two or more, and when the words before it say that it is one or the codes
        do so themselves: long, all of one shape, and more than half of them of letters and digits."""
        if len(spans) < 2:
            return []
        values = [text[slice(*s)] for s in spans]
        coded = [v for v in values if _is_coded(v)]
        told = (
            _TOLD[0] <= len(bare(values[0])) <= _TOLD[1]
            and len({_shape(v) for v in values}) == 1
            and len({len(part) for part in values[0].split("-")}) == 1  # an order's number is in unlike parts
            and 2 * len(coded) >= len(values)
            and all(strong(v) and _LEADS_WITH_WORD.match(v) is None for v in coded)
        )
        return spans if sure or told else []

    def _stands_alone(self, text: str, span: tuple[int, int]) -> bool:
        """Whether digits right after a word, with nothing to say they are its value, read as one: four or more, or
        three that end the words, and not a place on a map."""
        value = text[slice(*span)]
        if not bare(value).isdigit():
            return len(bare(value)) >= _UNLINKED_DIGITS
        if self._on_map.match(text, span[1]) is not None:
            return False
        return len(bare(value)) >= _UNLINKED_DIGITS or _ENDS.match(text, span[1]) is not None

    def _next(self, text: str, span: tuple[int, int], runs: _Runs) -> tuple[int, int] | None:
        """The next value of a list ("4471 and 8812", "4f9a-22bc" with "91ce-77da" under it): one of the same length
        with its marks in the same places or, after a comma or on a line of its own, one that mixes letters and digits
        as the one before it does. Beside it with only spaces between, it has to be long enough to be no word or number
        of the sentence."""
        between = _NEXT.match(text, span[1])
        if between is None:
            return None
        at = between.end()
        found = self._value_at(text, at, runs.end(at), linked=True, phrase=False, colon=True)
        if found is None:
            return None
        last, new = text[slice(*span)], text[slice(*found)]
        beside = not between.group().strip(" \t")
        if _shape(new) == _shape(last) and _is_coded(new) == _is_coded(last):
            return found if not beside or len(bare(new)) >= _BESIDE and _coded_or_digits(new) else None
        if beside or _ITEM_ENDS.match(text, found[1]) is None or _WORD_AND_NUMBER.fullmatch(new) is not None:
            return None
        if _shape(new) == _shape(last) and "-" in new:
            return found  # one of the list with only letters, or only digits, in it
        both_digits = new.isdigit() and last.isdigit() and len(new) >= _UNLINKED_DIGITS and not _YEAR.fullmatch(new)
        return found if both_digits or (_is_coded(new) and _is_coded(last)) else None

    def _led(self, text: str, pattern: re.Pattern[str]) -> Iterable[tuple[Secret, re.Match[str]]]:
        """A value said before its label ("4471 is the alarm code")."""
        for found in pattern.finditer(text):
            before = _LAST_VALUE.search(text, max(0, found.start() - _CONTEXT), found.start())
            if before is None:
                continue
            token = before.group(1)
            if self._numbered.search(text, max(0, before.start(1) - 80), before.start(1)) is not None:
                continue
            if any(c.isdigit() for c in token) and (strong(token) or _LETTERED.fullmatch(token)):
                about, called = self.words_of(found["named"]), f"{found['named']}{found['label']}"
                yield (
                    Secret(before.start(1), before.end(1), token, found["label"].casefold(), about, called=called),
                    found,
                )

    def _one_time(self, text: str) -> Iterable[Secret]:
        """A bare "code": one to get in with when it is called yours, when the words say what it opens, or when the
        words around it say so. A code of another kind ("discount", "area") never is."""
        found = [
            *((s, m, self._is_yours(text, m)) for s, m in self._labelled(text, self._code_after)),
            *((s, m, False) for s, m in self._led(text, self._code_before)),
            *((s, m, True) for s, m in self._led(text, self._your_before)),
        ]
        for secret, match, yours in found:
            place = match.groupdict().get("place")
            named = secret.about if place is None else self._named(text, match.start("label"))
            if named & self._ordinary:
                continue
            if place and self._place_name.search(place) and match["link"].strip():
                yield secret
                continue
            digits = sum(c.isdigit() for c in secret.value)
            only = bare(secret.value).isdigit() or _LETTERED.fullmatch(secret.value) is not None
            plain = secret.value.replace("-", "")
            mixed = 5 <= len(plain) <= 10 and plain.isalnum() and plain.isupper() and digits
            if only and not 4 <= digits <= 10 and not mixed:
                continue
            if not only and not mixed:
                continue
            around = text[max(0, secret.start - _CONTEXT) : secret.end + _CONTEXT]
            # One of letters and digits is as often a booking's or a shop's: only a word about signing in tells it.
            its_own = yours and only and not self.words_of(place or "") & self._ordinary
            if its_own or self._context.search(around) and (only or not self._a_booking(text, match, secret)):
                yield secret
        for entry in (*self._entry.finditer(text), *self._entry_with.finditer(text), *self._entry_code.finditer(text)):
            value = entry["value"]
            if 4 <= sum(c.isdigit() for c in value) <= 10 and not _a_date(value) and not _YEAR.fullmatch(value):
                yield Secret(*entry.span("value"), value, self.words["code_labels"][0])

    def _a_booking(self, text: str, match: re.Match[str], secret: Secret) -> bool:
        """Whether a code named by a word a booking is known by too ("your confirmation code is …") stands beside
        another such word ("flight", "reservation"): it is the booking's, though the message says to sign in."""
        if self._numbers.search(match.group()) is None:
            return False
        before = text[max(0, match.start() - _CONTEXT) : match.start()]
        after = text[max(match.end(), secret.end) : secret.end + _CONTEXT]
        return self._numbers.search(before) is not None or self._numbers.search(after) is not None

    def _is_yours(self, text: str, match: re.Match[str]) -> bool:
        """Whether a code is called the reader's own and said to be it: "your code is …", "this is your Acme code …"."""
        if not match["link"].strip():
            return self._this_is.search(text, max(0, match.start() - 120), match.start()) is not None
        line = re.split(r"[\n.,;:!?]", text[max(0, match.start() - _CONTEXT) : match.start()])[-1]
        return any(w.casefold() in self._yours for w in line.split()[-3:])

    def _short_forms(self, text: str) -> Iterable[Secret]:
        """A short name for a password with a colon after it, a name and its password on one line, and the number of a
        safe or a lock."""
        for pattern in (self._short, self._pair):
            taken, runs = 0, _Runs(text)
            for found in pattern.finditer(text):
                if found.start() < taken:
                    continue
                at = found.end()
                span = self._value_at(text, at, runs.end(at), linked=True, phrase=False, colon=True)
                if span is not None and pattern is self._short and bare(text[slice(*span)]).isdigit():
                    span = span if _ENDS.match(text, span[1]) else None  # "we pass: 300 people"
                if span is not None and (pattern is self._short or strong(text[slice(*span)])):
                    if (about := self._named(text, found.start())) & self._ordinary:
                        continue
                    taken = span[1]
                    yield Secret(*span, text[slice(*span)], found["label"].casefold(), about)
        for found in self._place.finditer(text):
            value = found["value"]
            if len(bare(value)) >= _UNLINKED_DIGITS and not _a_date(value) and _ENDS.match(text, found.end()):
                yield Secret(*found.span("value"), value, found["label"].casefold(), self._named(text, found.start()))

    # ---- a value its own shape gives away

    def _by_shape(self, text: str) -> Iterable[Secret]:
        for found in _KEY_BLOCK.finditer(text):
            yield Secret(*found.span(), found.group(), shape="key")
        for found in _USERINFO.finditer(text):
            yield Secret(*found.span(1), found.group(1), shape="link")
        for found in _KEY.finditer(text):
            run = found.group(1)
            if any(c.isdigit() for c in run) and any(c.isupper() for c in run) and any(c.islower() for c in run):
                yield Secret(*found.span(), found.group(), shape="key")
        for pattern in (self._keys, _SIGNED):
            for found in pattern.finditer(text):
                if any(c.isdigit() for c in found.group()) and any(c.isupper() for c in found.group()):
                    yield Secret(*found.span(), found.group(), shape="key")
        for found in _BEARER.finditer(text):
            if any(c.isdigit() for c in found.group(1)):
                yield Secret(*found.span(1), found.group(1), shape="key")
        taken, runs = 0, _Runs(text)
        for found in _SETTING.finditer(text):
            if found.start() >= taken:
                at = found.end()
                span = self._value_at(text, at, runs.end(at), linked=True, phrase=False, colon=True)
                if span is not None:
                    taken = span[1]
                    yield Secret(*span, text[slice(*span)], shape="key")
        for found in self._links.finditer(text):
            value = found["value"].rstrip(".,;:!")
            if len(value) >= (4 if found["name"].casefold() in self._any_length else _LINK_VALUE):
                yield Secret(found.start("value"), found.start("value") + len(value), value, shape="link")
        for found in _CARD.finditer(text):
            before = text[max(0, found.start() - 60) : found.start()]
            if _checked_card(re.sub(r"\D", "", found.group())) and not self._numbered.search(before):
                yield Secret(*found.span(), found.group(), shape="card")
        ids = [found.span() for found in _MADE_ID.finditer(text)]
        for found in _IBAN.finditer(text):
            if any(start <= found.start(1) < end for start, end in ids):
                continue
            value = found.group(1)
            while value and not _checked_iban(value):
                value = re.sub(r"(?:^|[ \u00a0-])[^ \u00a0-]*\Z", "", value)  # the next word was read with it
            if value:
                yield Secret(found.start(1), found.start(1) + len(value), value, shape="iban")

    def may_hold(self, written: str) -> bool:
        """Whether a text, or a record written out as JSON, could hold one at all: a quick look that says yes too
        often and never no by mistake, so most of a workspace is passed over without being read closely."""
        low = _together(written)
        return (
            self._hints.search(low) is not None
            or _SHAPE_HINT.search(written) is not None
            or self._keys.search(written.replace("\\n", " ")) is not None
            or self._links.search(written) is not None
        )

    def find(self, text: str) -> list[Secret]:
        """Every secret in a text, in order, none overlapping another."""
        if not text or not any(c.isalnum() for c in text):
            return []
        shapes = list(self._by_shape(text))
        marked: list[Secret] = []
        if self._any_label.search(text):
            marked += [s for s, _ in (*self._labelled(text, self._after), *self._led(text, self._before))]
            marked += self._under(text)
            marked += [
                s
                for s, _ in self._labelled(text, self._account)
                if sum(c.isdigit() for c in s.value) >= _ACCOUNT_DIGITS
            ]
        marked += [*self._one_time(text), *self._short_forms(text)]
        links = [m.span() for m in _URL.finditer(text)]
        marked = [s for s in marked if not any(a <= s.start < b for a, b in links)]
        kept: list[Secret] = []
        for secret in sorted([*shapes, *marked], key=lambda s: (s.start, -s.end)):
            if not kept or secret.start >= kept[-1].end:
                kept.append(secret)
        return kept


@lru_cache(maxsize=20_000)
def _known_as(value: str) -> tuple[re.Pattern[str], bool]:
    """How a known value is found again, and whether it says nothing on its own. It is searched for in the text as it
    stands, never in a copy in small letters, whose places can differ."""
    parts = [p for p in _NOT_BARE.split(value) if p]
    plain = "".join(parts)
    if plain.isdigit():
        body = f"{_GAP}{{0,2}}".join(plain)
        weak = len(plain) < _ALONE or _YEAR.fullmatch(plain) is not None
    else:
        body = r"[\W_]{0,3}".join(map(re.escape, parts))
        weak = len(plain) < _ALONE or not (strong(value) or len(parts) >= 3)
    # Part of a longer number or of a name with a number in it ("REQ-90417") is another value; "code-90417" is this one.
    return re.compile(rf"(?<![^\W_])(?<![0-9A-Z][-.]){_case(body)}(?![^\W_])"), weak


def _words_in(value: str) -> list[str]:
    return [p for p in _NOT_BARE.split(value) if p]


@lru_cache(maxsize=20_000)
def _however_written(value: str, digits: tuple[tuple[str, int], ...] = ()) -> re.Pattern[str]:
    """How a value the person marked is found where they are asked: its letters and digits in order, whatever small
    marks stand between them ("s-u-n", "7-3-1"), as words of their own ("sunflowers" is another word), a word joined
    to it by a mark ("WIFI-sunflower") included. `digits` are the words for them, for a number that may be written out
    ("seven three one")."""

    def one(c: str) -> str:
        said = "|".join(re.escape(w) for w, n in digits if str(n) == c)
        return f"(?:{re.escape(c)}|{said})" if said else re.escape(c)

    parts = [_LOOSE.join(map(one, part)) for part in _words_in(value)]
    body = rf"(?:[\W_]|{_ANY_TAG.pattern}){{0,6}}?".join(parts)
    return re.compile(rf"(?<![^\W_]){_case(body)}(?![^\W_])")


def places_of(text: str, value: str) -> list[tuple[int, int]]:
    """Where a text holds a value as words of its own, however its parts are joined there."""
    return [m.span() for m in _however_written(value).finditer(text)] if bare(value) else []


def holds_value(text: str, value: str) -> bool:
    return bool(places_of(text, value))


def is_part(value: str, whole_value: str) -> bool:
    """Whether a value is only some of the words of a longer one ("Blue42" of "Blue42 river stone")."""
    part, every = ([w.casefold() for w in _words_in(v)] for v in (value, whole_value))
    return 0 < len(part) < len(every) and any(every[i : i + len(part)] == part for i in range(len(every)))


def _case(body: str) -> str:
    return f"(?i:{body})"


def _odd(found: str, value: str) -> bool:
    """Whether a value stands written in a way that is more often something else: an amount, a day or a time."""
    if found.casefold() == value.casefold():
        return False
    return any(c in ",." for c in found) or _a_date(found) or _A_RANGE.fullmatch(found) is not None


class _Runs:
    """Where the unbroken run of characters that holds a place in a text ends, for places asked about in order: each
    run is read once, however many words stand in it."""

    def __init__(self, text: str):
        self.text, self.at, self.ends = text, 0, 0

    def end(self, at: int) -> int:
        if not self.at <= at < self.ends:
            space = _SPACE.search(self.text, at)
            self.at, self.ends = at, space.start() if space is not None else len(self.text)
        return self.ends


class _Lines:
    """The lines of one text with the codes each is made of, every line read once however many words stand above it."""

    def __init__(self, text: str):
        self.text = text
        self._read: dict[int, tuple[str, list[tuple[int, int]] | None, int]] = {}
        #: Where no list begins, by the end of the line that names it and whether its words say that one follows.
        self.none_below: set[tuple[int, bool]] = set()

    def at(self, at: int) -> tuple[str, list[tuple[int, int]] | None, int]:
        """The line that starts at a place, the codes in it, and where it ends."""
        if (known := self._read.get(at)) is None:
            end = self.text.find("\n", at)
            end = len(self.text) if end < 0 else end
            line = self.text[at:end].rstrip("\r")
            known = self._read[at] = (line, _codes_in(line) if len(line) <= _LEAD else None, end)
        return known


def _in_a_day(text: str, found: re.Match[str]) -> bool:
    """Whether a known number is the year of a day written in numbers ("2026-10-22", "22/10/2026")."""
    return _YEAR.fullmatch(found.group()) is not None and (
        _DAY_AFTER.match(text, found.end()) is not None
        or _DAY_BEFORE.search(text[max(0, found.start() - 8) : found.start()]) is not None
    )


def _holds(text: str, name: str | None) -> bool:
    """Whether a text holds a name as a word of its own."""
    return bool(name) and re.search(rf"(?i)(?<!\w){re.escape(name)}(?!\w)", text) is not None


def _codes_in(line: str) -> list[tuple[int, int]] | None:
    """The codes a line is made of, each as its place, or None when it says something else too."""
    found, at = [], 0
    while at < len(line):
        if (around := _AROUND.match(line, at)) is not None:
            at = around.end()
            continue
        code = _LISTED_CODE.match(line, at)
        if code is None or len(bare(code.group())) < _UNLINKED_DIGITS or _a_date(code.group()):
            return None
        found.append(code.span())
        at = code.end()
    values = [line[a:b] for a, b in found]
    if any(v.isalpha() for v in values) and any(v.isdigit() for v in values) and not any(map(_is_coded, values)):
        return None  # an amount and what it counts ("4471 boxes")
    return found


def _case_of(value: str) -> set[bool]:
    """Which cases the letters of a value are in: capital, small or both."""
    return {c.isupper() for c in value if c.isalpha()}


def _shape(value: str) -> str:
    """How long a value is and where its marks stand, whatever its letters and digits are."""
    return "".join("x" if c.isalnum() else c for c in value)


def _is_coded(value: str) -> bool:
    """Whether a value mixes letters and digits, as no word of a sentence does."""
    return any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def _coded_or_digits(value: str) -> bool:
    return _is_coded(value) or bare(value).isdigit()


@lru_cache(maxsize=8)
def _finder(words: tuple[tuple[str, tuple[str, ...]], ...], digits: tuple[tuple[str, int], ...]) -> Finder:
    return Finder(dict(words), digits)


def finder(cfg: Any) -> Finder:
    """The finder for the workspace's language, with the words set now."""
    settings = cfg.language.secrets
    digits = tuple(language_words(cfg.language, "due_number_words").items())
    return _finder(tuple((name, tuple(language_words(settings, name))) for name in LISTS), digits)


def replaced(text: str, secrets: Iterable[Secret], put: str | Callable[[Secret], str]) -> str:
    """The text with something else where each value stood."""
    out, at = [], 0
    for secret in secrets:
        out += [text[at : secret.start], put if isinstance(put, str) else put(secret)]
        at = secret.end
    return "".join([*out, text[at:]])
