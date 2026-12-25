"""Hiding the files and folders a text names (design 6.13): each path becomes "<path>", however the text writes it.

A path in an error or a log line can hold spaces, sit in quotes of any kind, end a sentence, carry a line number after
it, or have no file ending, and nothing in the text says where it stops. Quotes and file endings say so when they are
there; otherwise the path goes on until a word that can only be the message's own ("couldn't", "because"), or a mark
that ends a part of a sentence. Where that can't be told, the words are hidden: a report promises that no folder or
file name leaves, and a lost word costs less than a name.

Every search here is over one line and looks a set number of words ahead, so the time grows with the text and never
with its square.
"""

from __future__ import annotations

import hashlib
import pkgutil
import re
import sys
from functools import lru_cache
from pathlib import Path

import pydantic

PATH = "<path>"
#: What a known folder is called in a masked text (`engine.problems.known_folders`).
HOME = "~"
WORKSPACE = "<workspace>"
SOURCE = "<source>"
BACKUP = "<backup>"
SYNC = "<sync>"
_LABELS = (HOME, WORKSPACE, SOURCE, BACKUP, SYNC)

#: Where a path starts: a drive, a share, a file link, the home folder (by its mark or its variable), a known folder's
#: name, a usual top folder, any top folder with a name of several words under it, what follows the word "folder", or a
#: site's name with more after it and no scheme before it.
_START = re.compile(
    r"""(?<![\w/\\.%])(?:
        [A-Za-z]:[\\/]
        | \\\\(?:\\\\)?(?=[^\s"'<>,;)\\])
        | (?<!:)//(?=[\w.-]{1,255}/)
        | (?i:file):/{1,4}
        | (?:~|%[A-Z]{1,20}%|\$[A-Z]{1,20})[/\\]
        | <(?:workspace|source|backup|sync)>[/\\]
        | /(?i:home|Users|tmp|var|mnt|opt|root|media|Volumes|private|srv|etc|usr|run|Library|Applications|System|data
            |workspaces?|nfs|net|shares?|export|storage|cygdrive|snap)/
        | /(?=[\w.-]{1,60}/[\w.&'-]{1,60}(?:\ [A-Z0-9][\w.&'-]{0,60}){1,4}/)
        | (?<=\bfolder\ )(?!and/or|n/a)(?=[\w.&'-]{1,60}(?:\ [A-Z0-9][\w.&'-]{0,60}){0,4}/[^\s/])
        | (?=(?:[A-Za-z0-9-]{1,63}\.){1,6}[a-z]{2,24}(?<!\.py)(?<!\.yaml)(?<!\.json)/[^\s/])
    )""",
    re.VERBOSE,
)

#: The endings of files a person keeps. A name with one is hidden wherever it stands, with no folder before it too.
_DOCUMENTS = (
    "docx?|docm|dotx?|xlsx?|xlsm|pptx?|ppsx?|pdf|odt|ods|odp|rtf|txt|md|csv|tsv|eml|msg|mbox|ics|vcf|epub|html?|"
    "png|jpe?g|gif|heic|webp|tiff?|bmp|svg|mp3|m4a|wav|ogg|mp4|mov|avi|mkv|zip|7z|rar|gz|tar"
)
#: Endings that finish a path, on top of any short one in one letter case (`_ENDED`).
_KNOWN_END = re.compile(rf"\.(?:{_DOCUMENTS}|pages|numbers|key|ya?ml|jsonl?|py|log|db|sqlite3?|toml|ini)$", re.I)
_ENDED = re.compile(r"\.(?:[a-z][a-z0-9_-]{0,7}|[A-Z][A-Z0-9]{1,4})$")
#: A line or place in the file, written against its name.
_AT_LINE = re.compile(r"(?:(?::\d{1,9}){1,2}|\(\d{1,9}(?:,\s?\d{1,9})?\)|\[\d{1,9}\]|#L?\d{1,9})$")

_NAMED = re.compile(rf"\.(?:{_DOCUMENTS})(?!\w)", re.I)
#: What a file's name never holds where it stands in a line with no quotes.
_NOT_IN_NAME = frozenset(" \t\r\f\v\"'`“”‘’«»<>|:;,=()[]{}")
_QUOTED_NAME = re.compile(
    rf"""(?<!\w)(["'`“‘«])((?:[^"`“”«»\n'‘’]|(?<=\w)['’](?=\w)){{1,300}}?\.(?:{_DOCUMENTS}))(?=["'`”’»])""", re.I
)

#: How many words in a row without a separator or an ending are looked past for one that has it.
_AHEAD = 6
#: How many words before a file's name are read for the start of it.
_BACK = 12
#: How far a closing quote is looked for.
_QUOTE_AHEAD = 1024
_QUOTES = {"<": ">", "'": "'", '"': '"', "`": "`", "“": "”", "‘": "’", "«": "»", "(": ")", "[": "]"}
_TRAILING = ".,;:!?\"'`”’»)]}…"
_WORD = re.compile(r"\S+")
#: Marks after a word that end the part of the sentence the path is in.
_FIRM = frozenset(":;\"'`”’»")
#: Marks on their own that end it.
_ARROWS = frozenset(("->", "=>", "→", "|", "--"))

#: Words with a separator that are no path: "and/or", a fraction or a date, a media type, a protocol's version.
_ORDINARY = re.compile(
    r"(?:and/or|n/a|i/o|w/o|\d+/\d+(?:/\d+)?|[a-z]{2,6}/\d[\d.]*"
    r"|(?:application|text|image|audio|video|multipart|message|font)/[\w.+-]+)",
    re.I,
)


def _words(listed: str) -> frozenset[str]:
    return frozenset(listed.split())


#: Words that only the message itself can say, so an unquoted path with no ending stops before them.
_MESSAGE = _words(
    """is isn't was wasn't are aren't were weren't has hasn't had have haven't be been can can't cannot could couldn't
    does doesn't did didn't do don't will won't would wouldn't should shouldn't must may might fails failed failing
    exists already because again while took takes returned returns raised timed refused denied missing not but unless
    until though however gave gives needs holds held contains became stopped disappeared skipped when whose"""
)
#: Words that say what was done with a file, so an unquoted file's name starts after them.
_LEADS = _words(
    """open opened opening read reading write writing wrote written save saved saving copy copied copying move moved
    moving load loaded loading import imported importing export exported file files named called send sent attach
    attached find found parse parsed document attachment take hand handed add added delete deleted remove removed
    rename renamed keep kept fetch fetched the a an this that fault error problem failure"""
)
#: Words that lead on to a number ("after 3 tries", "line 12"): the number says they are the message's.
_BEFORE_NUMBER = _words("after before for in at on with by within over under line page row column code error")
#: Words that join one path to the next, or lead on to it.
_JOINS = _words("to and into from or as with in onto at over -> => → - – , &")
_SHORT_FORM = re.compile(r"(?:[A-Z][a-z]{0,3}|[A-Z]{1,3}|vs|no|etc)")


def code_file(text: str) -> bool:
    """Whether this names a file of code by its place, as a traceback does ("xml/etree/ElementTree.py"): it starts with
    a package the app has loaded and ends as code does."""
    first, slash, rest = text.partition("/")
    return bool(slash) and rest.endswith(".py") and loaded(first)


def short_ref(key: str) -> str:
    """What a log line calls an item whose own key can hold a file's, a folder's or a person's name: always the same
    few letters for the same key, which say nothing about it."""
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:8]


def loaded(package: str) -> bool:
    """Whether this is the name of a package that is code here: the app's own, Python's, one it has loaded, or one that
    came with it, which a line written before the last start can name."""
    return (
        package in ("engine", "api", "plugins")
        or package in sys.stdlib_module_names
        or package in sys.modules
        or package in _shipped()
    )


@lru_cache(maxsize=1)
def _shipped() -> frozenset[str]:
    """The packages that came with the app: those beside one it always loads."""
    beside = Path(pydantic.__file__).parent.parent
    return frozenset(found.name for found in pkgutil.iter_modules([str(beside)]))


def _separates(word: str) -> bool:
    """Whether a word holds a separator that makes it part of a path."""
    if "/" not in word and "\\" not in word:
        return False
    if len(word) > 200:
        return True
    return not _ORDINARY.fullmatch(word) and not code_file(_AT_LINE.sub("", word))


def _ends(line: str, start: int, stop: int) -> int:
    """Where a word that runs from `start` to `stop` ends without the marks and the line number after it. A bracket the
    word opened itself is its own."""
    end = stop
    while end > start:
        last = line[end - 1]
        if last in _TRAILING:
            opener = {")": "(", "]": "["}.get(last)
            near = line[max(start, end - 300) : end]
            if opener is None or near.count(opener) < near.count(last):
                end -= 1
                continue
        number = _AT_LINE.search(line, max(start, end - 24), end)
        if number is None or number.start() <= start:
            break
        end = number.start()
    return end


def _finished(line: str, start: int, end: int) -> bool:
    """Whether a word ends as a file's name does."""
    tail = line[max(start, end - 12) : end]
    return bool(_KNOWN_END.search(tail) or _ENDED.search(tail))


def _path_end(line: str, start: int, head: int, limit: int) -> int:
    """Where an unquoted path that starts at `start` ends, never past `limit` (where the next one starts). It takes
    each later word that holds a separator or a file's ending, with up to `_AHEAD` others between ("OneDrive - Employer
    Ltd\\Clients\\term sheet.docx"); with no ending at all it goes on to the first word that is the message's."""
    words = _WORD.finditer(line, start, limit)
    ahead: list[tuple[int, int, int]] = []  # each word read so far and not yet passed: start, end, end without marks

    def word(n: int) -> tuple[int, int, int] | None:
        while len(ahead) <= n:
            found = next(words, None)
            if found is None:
                return None
            ahead.append((found.start(), found.end(), _ends(line, found.start(), found.end())))
        return ahead[n]

    def stops(this: tuple[int, int, int], then: tuple[int, int, int] | None) -> bool:
        """Whether the part of the sentence ends with this word."""
        marks = line[this[2] : this[1]]
        if any(mark in _FIRM for mark in marks) or ")" in marks or "]" in marks:
            return True
        if any(mark in ".!?…" for mark in marks):
            shortened = marks == "." and _SHORT_FORM.fullmatch(line[this[0] : this[2]][-6:].rpartition("/")[2] or "")
            return then is None or not (line[then[0]].islower() or shortened)
        return False

    first = word(0)
    if first is None:
        return head
    end = max(head, first[2])
    here = first
    while True:
        done = _finished(line, here[0], here[2])
        taken = None
        passed = here
        said = False
        for n in range(1, 2 if done else _AHEAD + 2):
            then = word(n)
            if then is None or stops(passed, then):
                break
            core = line[then[0] : then[2]]
            if core in _ARROWS or core.startswith("<"):
                break
            separated = _separates(core)
            if (separated and not said) or (_KNOWN_END.search(core[-12:]) and (not done or separated)):
                taken = n
                break
            said = said or core.lower() in _MESSAGE
            passed = then
        if taken is not None:
            here = ahead[taken]
            del ahead[:taken]
            end = here[2]
            continue
        if done:
            return end
        break
    # No ending: the words after it are the path's until one that is the message's.
    n = 1
    last: list[int] = [end]
    joins = 0
    while (then := word(n)) is not None and not stops(ahead[n - 1], then):
        core = line[then[0] : then[2]]
        plain = core.lower().lstrip("(")
        follows = word(n + 1)
        number = follows is not None and line[follows[0]].isdigit()
        if (
            plain in _MESSAGE
            or (plain in _BEFORE_NUMBER and number)
            or (core.startswith("(") and (plain in _BEFORE_NUMBER or plain[:1].isdigit()))
            or core in _ARROWS
            or core[:1] in "<\"'`“‘"
            or "=" in core
            or ("," in line[ahead[n - 1][2] : ahead[n - 1][1]] and core[:1].islower())
        ):
            break
        end = then[2]
        joins = joins + 1 if core.lower() in _JOINS else 0
        last.append(end)
        n += 1
        if n > 64:  # passed words are let go, so a long line keeps a short list
            del ahead[: n - 2]
            n = 2
    if limit < len(line) and joins and len(last) > joins:
        return last[-1 - joins]  # "to", "and": they lead on to the next path
    return end


def _closing(line: str, quote: str, start: int) -> int:
    """Where the quote opened before a path closes; -1 when it doesn't within `_QUOTE_AHEAD`. An apostrophe inside a
    word is no closing quote, and neither is one with more of the path after it before the next."""
    stop = min(len(line), start + _QUOTE_AHEAD)
    if quote in ")]":
        depth = 0
        for at in range(start, stop):
            if line[at] == _QUOTES_BACK[quote]:
                depth += 1
            elif line[at] == quote:
                if depth == 0:
                    return at
                depth -= 1
        return -1
    found = -1
    at = line.find(quote, start, stop)
    while at >= 0:
        if not (at + 1 < len(line) and (line[at + 1].isalnum() or line[at + 1] == "_")):
            if found >= 0 and not ("/" in line[found:at] or "\\" in line[found:at]):
                break
            found = at
        at = line.find(quote, at + 1, stop)
    return found


_QUOTES_BACK = {")": "(", "]": "["}


def _paths(line: str) -> str:
    """Each path of one line that says it is one by how it starts."""
    out: list[str] = []
    done = 0
    found = _START.search(line)
    while found is not None:
        start = found.start()
        head = max(found.end(), start + 1)
        close = _QUOTES.get(line[start - 1]) if start else None
        end = _closing(line, close, head) if close else -1
        if line.startswith(PATH, head):
            end = head + len(PATH)  # masked before
        after = _START.search(line, max(head, end))
        if end < 0:
            end = _path_end(line, start, head, after.start() if after is not None else len(line))
        label = line[start : head - 1]
        out.append(line[done:start])
        if label in _LABELS:
            out.append(line[start:head] + (PATH if end > head else ""))
        else:
            out.append(PATH)
        done = max(end, head)
        found = after if after is None or after.start() >= done else _START.search(line, done)
    return "".join(out) + line[done:] if out else line


def _first_word(line: str, since: int, start: int, folder: bool) -> int:
    """Where an unquoted file's name starts, when its last word starts at `start`: the words before it that hold a
    separator are its own ("Clients/Fern Hollow/offer letter.docx"), and so is each plain one after the message's last
    ("couldn't open Fern Hollow offer.docx"). A word that joins is passed only while no separator was seen (`folder`),
    and is the name's when a word of the name comes before it ("letter to counsel.docx")."""
    for word in list(_WORD.finditer(line, since, start))[: -_BACK - 1 : -1]:
        said = word.group(0)
        plain = said.lower().lstrip("([<\"'`“‘")
        if said[-1] in ".,;:)]>" or "://" in said or said in _ARROWS or plain in _MESSAGE or plain in _LEADS:
            break
        if _separates(said):
            folder = True
        elif plain in _JOINS or plain in _BEFORE_NUMBER:
            if folder:
                break
            continue
        start = word.start() + len(said) - len(said.lstrip("([<\"'`"))
        given = max(said.rfind("="), said.rfind(":"))
        if given >= 0:
            return word.start() + given + 1
    return start


def _names(line: str) -> str:
    """Each file name with a document's ending, with no folder that says it is a path: a quoted one whole, any other
    from its first word that is surely its own."""
    line = _QUOTED_NAME.sub(lambda m: m.group(1) + PATH, line)
    out: list[str] = []
    done = 0
    for found in _NAMED.finditer(line):
        if found.start() < done:
            continue
        start = found.start()
        while start > done and line[start - 1] not in _NOT_IN_NAME:
            start -= 1
        name = line[start : found.end()]
        if not any(c.isalnum() for c in name[: found.start() - start]) or "://" in name:
            continue
        start = _first_word(line, max(done, start - 200), start, folder="/" in name or "\\" in name)
        out.append(line[done:start])
        out.append(PATH)
        done = found.end()
    return "".join(out) + line[done:] if out else line


#: A quoted value with one line break in it.
_BROKEN = re.compile(r"""(?<!\w)(["'`])([^"'`\n]{1,300})\n([^"'`\n]{1,300}\1(?!\w))""")


def hide_paths(text: str) -> str:
    """The text with each file and folder it names as "<path>". One under a known folder keeps that folder's name
    ("<workspace>/<path>"). A quoted one with a line break in it is read as one line."""
    text = _BROKEN.sub(lambda m: m.group(0).replace("\n", " ") if _START.match(m.group(2)) else m.group(0), text)
    if _START.search(text) is not None:
        text = "\n".join(_paths(line) for line in text.split("\n"))
    if _NAMED.search(text) is not None:
        text = "\n".join(_names(line) for line in text.split("\n"))
    return text
