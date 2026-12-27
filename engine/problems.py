"""The last failures, kept in detail so a person can send them with their feedback (design 7, Help).

A failure is a failed call to an AI account, a failed account check, a failed read of a source, or an unexpected error
in the app or its worker. The first three are already recorded where they happen (the runs, the source reads and the
last account check); the last is appended here to `problems.jsonl` in the workspace's private folder, a short line each
(time, where, exception type, masked message, never a traceback), kept to the newest few.

What a report holds is what a maintainer needs: when, what was being done, the account's kind, adapter and program
version, the request's settings, the status and the error's kind. Never an error's or a service's own text: an agent's
error can carry the assistant's answer, and a service's can quote the request. Never the packet, the request, any mail,
note or record text, a file's name, or a person's or project's name. The full error stays in the app's log, masked
(`mask`): keys, tokens and passwords become "<secret>", email addresses "<address>", paths "<path>", names of the
workspace's own people, projects, files and organizations "<name>", and a URL keeps only its scheme and host. The app
sends nothing: the person reads the lines and sends them, or not.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from http import HTTPStatus
from typing import Any, Literal
from urllib.parse import urlsplit

from engine.ai.task import NO_WORK_KINDS
from engine.mask_paths import BACKUP, HOME, PATH, SOURCE, SYNC, WORKSPACE, code_file, hide_paths, loaded
from engine.secrets import SecretError, resolve_secret
from engine.state_file import changing, write_whole

log = logging.getLogger(__name__)

FILE = "problems.jsonl"
#: How many lines are kept for each problem the person may be offered.
KEEP_FACTOR = 5
#: The most characters of an error's text a line keeps (after masking).
TEXT_LIMIT = 400
#: A value shorter than this is never taken for a secret by its value alone.
MIN_SECRET = 6
SECRET = "<secret>"
ADDRESS = "<address>"
NAME = "<name>"
#: What stands in for something masked: a value that is already one of these is left alone.
MARKS = (SECRET, ADDRESS, PATH, NAME)

Doing = Literal["task", "account_check", "source_read", "app"]


@dataclass(frozen=True)
class Problem:
    """One failure as the person will see it, already masked. `what` is the task kind, the part of an account check, the
    connector of a source or where in the app, by `doing`. `text` holds only words the app writes itself (the checks
    that sent a stopped request back), never an error's or a service's text."""

    at: datetime
    doing: Doing
    what: str | None = None
    service: str | None = None
    adapter: str | None = None
    program_version: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    status: int | None = None
    error_kind: str | None = None
    text: str = ""
    #: How many times this same failure happened in the window, and when the first of them was (`at` is the last).
    count: int = 1
    first: datetime | None = None


# --- masking -------------------------------------------------------------------------------------------------------

# Every pattern here reads a text once: a run of characters is matched whole and never tried again from its middle, so
# the time grows with the text and not with its square.
_URL_REST = re.compile(r"""://[^\s"'<>)\]}]+""")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,30}$")
_ADDRESS = re.compile(r"(?<![\w.%+'-])[\w.%+'-]++@[\w-]++(?:\.[\w-]++)++")
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic)(\s++)[A-Za-z0-9._~+/=-]{8,}")
_KEYLIKE = re.compile(r"(?i)key|token|secret|password|passwd|pwd|credential|authorization|auth")
#: A name and the mark that gives it a value ("api_key: ", "token="), and the value.
_NAMED_VALUE = re.compile(r"""(?<![\w-])([\w-]++)["']?\s*+[:=]\s*+""")
_VALUE = re.compile(r"""(["']?)([^\s"',;&})]++)""")
_SECRET_SAID = re.compile(
    r"""(?ix)\b((?:key|token|secret|password|credential)s?\s++(?:provided|supplied|given|used|sent|received|presented)
    \s*+[:=]?\s*+)(["']?)([^\s"',;&})]++)"""
)
#: A password or a token said with no mark before it ("password abc4def"), when it is no plain word or number.
_SECRET_PLAIN = re.compile(
    r"""(?ix)\b((?:password|passwd|passphrase|passcode|token|secret)\s++(?:(?:is|was)\s++)?["']?)
    (?=[^\s"',;:&})/]{0,100}[a-z])(?=[^\s"',;:&})/]{0,100}\d)([^\s"',;:&})/]{6,}+)(?![:/])"""
)
#: A word with a number inside it, as a key has and a plain word doesn't.
_NUMBER_INSIDE = re.compile(r"[A-Za-z]\d++[A-Za-z]")
#: The name of a mail server or of a computer, written with no scheme: a usual site's ending, a network's own, or a
#: first part that says what service it is.
_HOST = re.compile(
    r"""(?x)(?<![\w/@.\\-])(?:
        (?:[A-Za-z0-9-]{1,63}+\.){1,6}(?:com|org|net|edu|gov|co\.[a-z]{2}|local|lan|internal|corp)
        | (?:imaps?|smtp|e?mail|pop3?|webmail|exchange|autodiscover|calendar|caldav|dav|ftp|vpn|www)\d{0,2}
          (?:\.[A-Za-z0-9-]{1,63}+){1,5}\.[a-z]{2}
    )(?![\w-]|\.\w)"""
)
_OWN_NETWORK = (".local", ".lan", ".internal", ".corp")
#: A line of a mail's head or of a calendar entry, which holds a person's or a matter's name.
_HEAD_LINE = re.compile(
    r"\b((?:Subject|From|To|Cc|Bcc|Reply-To|Sender|SUMMARY|DESCRIPTION|LOCATION|ORGANIZER|ATTENDEE): *+)(?!<)([^\n]++)"
)
_LONG_RUN = re.compile(r"[A-Za-z0-9_\-+/=.~]{20,}")
#: A run longer than this is never a word, a name of code or a rule of dashes to read: it is taken out whole.
LONGEST_RUN = 200
_PREFIXED = re.compile(r"\b[A-Za-z]{2,10}[-_][A-Za-z0-9_-]{20,}")
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|$)", re.S
)
_STATUS = re.compile(r"\bHTTP[ /]?([1-5]\d\d)\b")


def _host_only(url: str) -> str:
    """A URL as its scheme and host alone: no user, port, path, query or fragment."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return "<url>"
    if not host:
        return "<url>"
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme.lower()}://{shown}"


def _hide_urls(text: str) -> str:
    """Each URL by its scheme and host alone. A link to a file is left for the path rule, which knows where a name with
    spaces ends."""
    if "://" not in text:
        return text
    out: list[str] = []
    done = 0
    for rest in _URL_REST.finditer(text):
        scheme = _SCHEME.search(text, max(done, rest.start() - 31), rest.start())
        if scheme is None or scheme.group(0).lower().endswith("file"):
            continue
        out.append(text[done : scheme.start()])
        out.append(_host_only(text[scheme.start() : rest.end()]))
        done = rest.end()
    return "".join(out) + text[done:] if out else text


def _hide_named_values(text: str) -> str:
    """The value given to each key-like name ("api_key=...") as "<secret>"."""
    out: list[str] = []
    done = 0
    for named in _NAMED_VALUE.finditer(text):
        name = named.group(1)
        if named.start() < done or not _KEYLIKE.search(name):
            continue
        given = _VALUE.match(text, named.end())
        value = given.group(2).rstrip(".") if given is not None else ""
        if _ERROR_NAME.search(name) and (name == "KeyError" or not _NUMBER_INSIDE.search(value)):
            continue  # what follows an error's type is its message, unless it can only be a key
        if not value or value in MARKS or given is None or not _looks_secret_value(value, bool(given.group(1))):
            continue
        out.append(text[done : given.start(2)])
        out.append(SECRET)
        done = given.start(2) + len(value)
    return "".join(out) + text[done:] if out else text


def _looks_secret_value(value: str, quoted: bool) -> bool:
    """A value after a key-like name is masked unless it is a short plain word, so a sentence like "key: missing" keeps
    its meaning while "key=abc123" and a quoted value do not."""
    if quoted or len(value) >= 12:
        return True
    if value.isdigit() and len(value) < 8:  # a count or a limit, such as a token limit
        return False
    return not value.isalpha() and len(value) >= 3


def _mixed(token: str) -> bool:
    """Whether an ASCII token holds two kinds of character that a plain word doesn't mix: letters and digits, or
    capitals and small letters."""
    small, large = _SMALL.search(token), _LARGE.search(token)
    return (small is not None and large is not None) or (
        (small is not None or large is not None) and _DIGIT.search(token) is not None
    )


_SMALL, _LARGE, _DIGIT = re.compile(r"[a-z]"), re.compile(r"[A-Z]"), re.compile(r"[0-9]")


def _host(m: re.Match[str]) -> str:
    """A computer's name as "<address>". An ending that only a network's own names have can be a name of code
    ("threading.local")."""
    first = m.group(0).partition(".")[0]
    return m.group(0) if m.group(0).endswith(_OWN_NETWORK) and loaded(first) else ADDRESS


def _code_name(found: str) -> bool:
    """Whether a token names code that is really here: a dotted name or a file of code that starts with a package the
    app has loaded, or an error's type. Any other could be a person's or a file's name."""
    found = found.rstrip(".")
    if _PYTHON_NAME.fullmatch(found):
        return loaded(found.partition(".")[0]) or _ERROR_NAME.search(found) is not None
    return code_file(found)


def swap_folders(text: str, folders: Iterable[tuple[str, str]]) -> str:
    """Each known folder in the text by its name ("~", "<workspace>"), longest first, as written or with its separators
    turned or doubled (as Python shows a Windows path inside an error): before the path rule, so a folder whose own
    name holds a space is taken whole."""
    for folder, label in sorted(folders, key=lambda kv: -len(kv[0])):
        folder = folder.rstrip("/\\")
        if len(folder) < 3:
            continue
        for form in dict.fromkeys((folder, folder.replace("\\", "/"), folder.replace("\\", "\\\\"))):
            text = re.sub(re.escape(form) + r"(?=$|[/\\\s'\"<>,;:)\]])", lambda _m, lb=label: lb, text)
    return text


#: A name ending like an exception's class ("KeyError"), never taken for a key-like name.
_ERROR_NAME = re.compile(r"(?:Error|Exception|Warning)$")
#: A dotted Python name (a module's parts, then a class or function), as an error's type is written.
_PYTHON_NAME = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*+\.)++[A-Za-z_][A-Za-z0-9_]*+")


def mask(
    text: str,
    secrets: Iterable[str] = (),
    names: Iterable[str] = (),
    keep: Iterable[str] = (),
    folders: Iterable[tuple[str, str]] = (),
) -> str:
    """The text with what must not leave this computer replaced: the exact values in `secrets` and anything shaped like
    a key, token or password ("<secret>"), email addresses ("<address>"), a URL's all but its scheme and host, file
    paths ("<path>"), and each of `names` as a whole word ("<name>"). `keep` is text that looks like a token but is
    not (a model's id, which an error names). `folders` are known folders and their names (`known_folders`), swapped
    before the address and path rules run. An error's type ("sqlite3.OperationalError", "KeyError") is never taken for
    a key."""
    if not text:
        return ""
    held = {k for k in keep if k}
    for value in sorted({s for s in secrets if len(s) >= MIN_SECRET}, key=len, reverse=True):
        text = text.replace(value, SECRET)
    text = _PRIVATE_KEY.sub(SECRET, text)
    text = swap_folders(_hide_urls(text), folders)  # before the addresses: a folder's name may hold an "@"
    text = _ADDRESS.sub(ADDRESS, text)
    text = hide_paths(text)
    text = _KEY_ERROR.sub(lambda m: m.group(1) + _QUOTED.sub(_quoted, m.group(2)), text)
    text = _AUTH_SCHEME.sub(lambda m: f"{m.group(1)}{m.group(2)}{SECRET}", text)

    def said_value(m: re.Match[str]) -> str:
        value = m.group(3).rstrip(".")
        if not value or value in MARKS or not _looks_secret_value(value, bool(m.group(2))):
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{SECRET}{m.group(3)[len(value) :]}"

    text = _hide_named_values(text)
    text = _SECRET_SAID.sub(said_value, text)
    text = _SECRET_PLAIN.sub(lambda m: m.group(1) + SECRET, text)
    text = _HEAD_LINE.sub(lambda m: m.group(1) + NAME, text)
    text = _HOST.sub(_host, text)

    def token(m: re.Match[str]) -> str:
        found = m.group(0)
        if len(found) > LONGEST_RUN:
            return SECRET if _SMALL.search(found) or _LARGE.search(found) or _DIGIT.search(found) else found
        if found in held or any(h in found for h in held if len(h) >= 8) or not _mixed(found):
            return found
        return found if _code_name(found) else SECRET

    text = _LONG_RUN.sub(token, text)
    text = _PREFIXED.sub(lambda m: m.group(0) if m.group(0) in held or not _mixed(m.group(0)) else SECRET, text)
    return _hide_names(text, names if isinstance(names, frozenset) else frozenset(names))


#: How many times its limit a text is read before it is masked and cut: masking makes a text shorter, so what shows at
#: the end was read whole, and a text of any size costs no more than this.
READ_FACTOR = 8
_BREAK = re.compile(r"""[\s,;&"'(){}\[\]|<>]""")


def cut_first(text: str, limit: int) -> str:
    """The start of a text, as much as a line of `limit` characters can show once it is masked. It is cut between
    words, so half an address or half a key, which no rule would know, never shows."""
    most = limit * READ_FACTOR
    if len(text) <= most:
        return text
    at = next((n for n in range(most, 0, -1) if _BREAK.match(text[n])), most)
    return text[:at] + "…"


#: What a message quotes: from a quote that opens (Python puts a b before one for bytes) to the next that closes, never
#: an apostrophe inside a word.
_QUOTED = re.compile(r"""(?:(?<!\w)|(?<=\Wb)|(?<=\Ab))(["'])((?:(?!\1)[^\n]|(?<=\w)\1(?=\w)){1,400}+)\1(?!\w)""")
_KEY_ERROR = re.compile(r"(\bKeyError: )([^\n]{1,1000})")
#: A field's name as many services write one ("threadId"): small letters, then a word that says what kind of value.
_FIELD = re.compile(
    r"[a-z]{2,20}(?:Ids?|Tokens?|Names?|Types?|Times?|Dates?|Urls?|Uris?|Lists?|Keys?|Kind|Status|Counts?|Size|Data"
    r"|Headers?|Parts?|Body|Zone|Links?|Text|Info|Settings?|Address(?:es)?|Labels?)"
)
#: A value with nothing left to hide: what stands for something masked, and marks.
_MASKED = re.compile(r"(?:<(?:secret|address|path|name|url|workspace|source|backup|sync)>|\W)+")
#: Errors whose message quotes the names of code, not what was read.
_ABOUT_CODE = (
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "AttributeError",
    "NameError",
    "UnboundLocalError",
    "ImportError",
    "ModuleNotFoundError",
    "TypeError",
)
#: What a service answered, or its address with nothing after it, as a web error quotes them.
_ANSWER = re.compile(
    rf"[1-5]\d\d (?:{'|'.join(re.escape(s.phrase) for s in HTTPStatus)})|[a-z]{{2,10}}://[\w.-]{{1,253}}", re.ASCII
)
_PHRASES = frozenset(s.phrase for s in HTTPStatus)
_CODE_WORD = re.compile(r"[A-Za-z_][\w.-]{0,100}")


def _quoted(m: re.Match[str], known: frozenset[str] = frozenset()) -> str:
    """A quoted value of an error's message: kept when it is a word of the code (`known`), a field's name or already
    masked, else "<name>", since it can be a person's or a file's name."""
    mark, value = m.group(1), m.group(2)
    if value in known or _MASKED.fullmatch(value) or _FIELD.fullmatch(value) or _ANSWER.fullmatch(value):
        return f"{mark}{value}{mark}"
    return f"{mark}{NAME}{mark}"


def hide_message(
    kind: str, message: str, hide: Callable[[str | None], str], known: frozenset[str] = frozenset()
) -> str:
    """An error's message as it may be written: masked by `hide`, then each value it quotes hidden unless it is a word
    of the code. `kind` is the error's type; `known` the words the code that raised it holds (`code_words`)."""
    lines = hide(message).split("\n")
    plain = kind.rpartition(".")[2] in _ABOUT_CODE

    def quoted(m: re.Match[str]) -> str:
        return m.group(0) if plain and _CODE_WORD.fullmatch(m.group(2)) else _quoted(m, known)

    def keyed(m: re.Match[str]) -> str:
        word = m.group(0)
        return SECRET if _NUMBER_INSIDE.search(word) and not any(word in text for text in known) else word

    # The app's own errors say later lines themselves; a library's quote what it read there.
    own = kind.startswith(_OWN)
    out: list[str] = []
    for n, line in enumerate(lines):
        if n and not own and not _said_by_code(line, kind, known):
            if kind.rpartition(".")[2] == "ValidationError":
                out.append(_field_place(line))
                continue
            if out[-1] != "…":
                out.append("…")
            continue
        out.append(_hide_titles(_ONE_WORD.sub(keyed, _QUOTED.sub(quoted, line)), known))
    return "\n".join(out)


#: How the type of an error of the app's own, or of an add-on's, starts.
_OWN = ("engine.", "api.", "plugins.")
#: Where in a file a reader stopped, as it says on a line of its own.
_IN_FILE = re.compile(r"""\s*in "[^"\n]*", line \d+, column \d+:?""")


def _field_place(line: str) -> str:
    """Where a check refused a value ("people.3.email"), with each part that is no field of a form the app has as
    "<name>": a value kept under a person's or a file's name is found by that name."""
    from pydantic import BaseModel

    fields: set[str] = set()
    todo: list[type] = [BaseModel]
    while todo:
        form = todo.pop()
        todo += form.__subclasses__()
        fields.update(getattr(form, "__pydantic_fields__", None) or ())
    return ".".join(part if part.isdigit() or part in fields else NAME for part in line.split("."))


def _said_by_code(line: str, kind: str, known: frozenset[str]) -> bool:
    """Whether a later line of an error's message is the code's own words: with no word in it, a place in a file, what a
    check says of a field, or a line the code that raised it holds. Any other can be the text that was read."""
    said = line.strip()
    if not any(c.isalnum() for c in said) or _IN_FILE.fullmatch(line):
        return True
    if kind.rpartition(".")[2] == "ValidationError":
        return line.startswith("  ")
    return any(
        said.startswith(own) for text in known if "\n" in text for own in map(str.strip, text.split("\n")) if " " in own
    )


_SPELLED = re.compile(r"(?<!\w)(?<!\w['’-])[^\W\d_]\w*+(?:['’-]\w++)*+(?: [^\W\d_]\w*+(?:['’-]\w++)*+)++")
_ONE_WORD = re.compile(r"(?<![\w<])\w{8,100}+(?!>)")


def _hide_titles(line: str, known: frozenset[str]) -> str:
    """Two or more words in a row that each start with a capital, as a person's or a matter's name does, as "<name>":
    not one of the usual answers of a web server, nor words the code holds."""

    def hide(m: re.Match[str]) -> str:
        out: list[str] = []
        run: list[str] = []

        def close() -> None:
            said = " ".join(run)
            fixed = len(run) < 2 or said in _PHRASES or any(said in text for text in known)
            out.extend(run if fixed else [NAME])
            run.clear()

        for word in m.group(0).split(" "):
            if word[0].isupper() and not word.isupper():
                run.append(word)
                continue
            close()
            out.append(word)
        close()
        return " ".join(out)

    return _SPELLED.sub(hide, line)


def code_words(error: object, depth: int = 8) -> frozenset[str]:
    """The words written in the code an error went through: the names and fixed texts of each function in its traceback
    and in those of what led to it. A key among them was asked for by the code, so it is no person's name."""
    found: set[str] = set()
    todo: list[tuple[Any, int]] = [(error, 0)]
    seen: set[int] = set()

    def words(values: Iterable[Any]) -> None:
        for value in values:
            if isinstance(value, str):
                found.add(value)
            elif isinstance(value, (tuple, frozenset)):
                words(value)

    while todo:
        this, at = todo.pop()
        if not isinstance(this, BaseException) or id(this) in seen or at > depth:
            continue
        seen.add(id(this))
        trace = this.__traceback__
        while trace is not None:
            code = trace.tb_frame.f_code
            words(code.co_consts)
            words((code.co_names, code.co_varnames))
            trace = trace.tb_next
        todo += [(this.__cause__, at + 1), (this.__context__, at + 1)]
        if isinstance(this, BaseExceptionGroup):
            todo += [(sub, at + 1) for sub in this.exceptions]
    return frozenset(found)


@lru_cache(maxsize=4)
def _name_index(names: frozenset[str]) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """The names to hide, grouped by their first word in lower case (longest first), so a text is scanned once however
    many names the workspace holds. A name that does not start with a word character is kept apart."""
    by_word: dict[str, list[str]] = {}
    odd: list[str] = []
    for name in sorted({n.strip() for n in names if len(n.strip()) >= 3}, key=len, reverse=True):
        first = re.match(r"\w+", name)
        if first:
            by_word.setdefault(_low(first.group(0)), []).append(_low(name))
        else:
            odd.append(name)
    return {k: tuple(v) for k, v in by_word.items()}, tuple(odd)


def _low(text: str) -> str:
    """A text in small letters, each letter in its own place: the one letter whose small form takes two is put as the
    plain letter it stands for."""
    return text.replace("\u0130", "I").lower()


def _hide_names(text: str, names: frozenset[str]) -> str:
    """Each of `names` as a whole word, in any letter case, replaced by "<name>": one pass over the text, never one
    pass per name."""
    if not names:
        return text
    by_word, odd = _name_index(names)
    low = _low(text)
    out: list[str] = []
    done = 0
    for word in re.finditer(r"\w+", low):
        if word.start() < done:
            continue
        for name in by_word.get(word.group(0), ()):
            end = word.start() + len(name)
            if low.startswith(name, word.start()) and not (end < len(low) and re.match(r"\w", low[end])):
                out.append(text[done : word.start()])
                out.append(NAME)
                done = end
                break
    text = "".join(out) + text[done:] if out else text
    for name in odd:
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", NAME, text, flags=re.IGNORECASE)
    return text


def _config_values(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for value in node.values():
            yield from _config_values(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _config_values(value)


def resolved_secrets(ws: Any, cfg: Any, env: Mapping[str, str] | None = None) -> set[str]:
    """The values of the workspace's own secrets: every `env:` or `file:` reference in the settings (accounts, sources,
    add-ons) that resolves, and each key the app keeps in its private folder. Only the values, never where from."""
    env = os.environ if env is None else env
    found: set[str] = set()
    for model in getattr(cfg, "files", {}).values():
        try:
            data = model.model_dump(mode="json")
        except Exception:  # a file's model that can't be shown holds no secret this can name
            continue
        for value in _config_values(data):
            scheme = value.partition(":")[0]
            if scheme in ("env", "file") and ":" in value:
                try:
                    secret = resolve_secret(value, env)
                except (SecretError, OSError):
                    continue
                if secret:
                    found.add(secret)
    try:
        for path in (ws.private_dir / "keys").iterdir():
            if path.is_file():
                found.add(path.read_text(encoding="utf-8").strip())
    except OSError:
        pass
    return {s for s in found if len(s) >= MIN_SECRET}


def own_names(store: Any) -> set[str]:
    """The names the workspace's records give people, projects, organizations, teams and files: what an error's text
    must not repeat."""
    view = store.read()
    names: set[str] = set()
    for stored in view.list("person"):
        data = stored.data
        full = str(data.get("full_name") or "")
        names.add(full)
        names.update(part for part in re.split(r"[\s,]+", full) if len(part) >= 3)
        names.update(str(a) for a in data.get("aliases") or [])
        if data.get("first_name"):
            names.add(str(data["first_name"]))
    for kind in ("project", "organization", "team", "file"):
        for stored in view.list(kind):
            if stored.data.get("name"):
                names.add(str(stored.data["name"]))
    return {n for n in names if len(n.strip()) >= 3}


@dataclass(frozen=True)
class Masker:
    """What to hide, found once: callable on a text."""

    secrets: frozenset[str] = frozenset()
    names: frozenset[str] = frozenset()
    keep: frozenset[str] = frozenset()
    folders: tuple[tuple[str, str], ...] = ()

    def __call__(self, text: str | None) -> str:
        return mask(text or "", self.secrets, self.names, self.keep, self.folders)


def masker_for(ws: Any, store: Any, cfg: Any, env: Mapping[str, str] | None = None) -> Masker:
    models = {
        model
        for provider in getattr(getattr(cfg, "ai", None), "providers", {}).values()
        for model in provider.models.values()
    }
    return Masker(
        frozenset(resolved_secrets(ws, cfg, env)),
        frozenset(own_names(store)),
        frozenset(models),
        tuple(known_folders(ws, cfg)),
    )


def known_folders(ws: Any, cfg: Any) -> list[tuple[str, str]]:
    """The folders of this computer an error may name, each with what it is called in a masked text: the home folder,
    the workspace, each configured source's folder, the backup folders (this computer's own and each target) and the
    synced folder. A setting that can't be read adds nothing."""
    from pathlib import Path

    found: list[tuple[str, str]] = []

    def add(raw: Any, label: str) -> None:
        text = str(raw or "").strip()
        if not text:
            return
        try:
            path = Path(text).expanduser()
            if not path.is_absolute():
                path = Path(ws.root) / path
            found.append((str(path), label))
        except (OSError, RuntimeError, ValueError):
            found.append((text, label))

    with contextlib.suppress(RuntimeError, KeyError):
        add(Path.home(), HOME)
    add(getattr(ws, "root", ""), WORKSPACE)
    with contextlib.suppress(Exception):  # settings in an unexpected shape name no folder
        for source in cfg.watch.sources:
            add((source.settings or {}).get("path"), SOURCE)
    with contextlib.suppress(Exception):
        backups = cfg.storage.backups
        for target in backups.targets:
            add(target.path, BACKUP)
        from engine.backup import local_folder

        add(local_folder(ws, backups), BACKUP)
    with contextlib.suppress(Exception):
        add(cfg.storage.sync.folder, SYNC)
    return found


def _cut(text: str, limit: int = TEXT_LIMIT) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def status_of(text: str | None) -> int | None:
    """The HTTP status the adapters write at the start of a failed call's text, if there is one."""
    found = _STATUS.search(text or "")
    return int(found.group(1)) if found else None


# --- the app's own errors ------------------------------------------------------------------------------------------


def note(
    ws: Any,
    store: Any,
    cfg: Any,
    where: str,
    error: BaseException,
    *,
    now: datetime | None = None,
    env: Mapping[str, str] | None = None,
    traceback: bool = True,
) -> None:
    """Log an unexpected error once and keep a line about it: when, where (a short fixed label), the exception's type
    and its message with the secrets, addresses, paths and names masked. No traceback in the line. With `traceback`
    the log gets the error's traceback; without, one line with where it failed (its type and frames, never its
    message), for an error that repeats. Lines are kept by where and type: a repeat adds to its line's count, keeps
    when it first happened and moves the line to the newest, so one failure never pushes the others out. Never raises:
    the place that failed goes on."""
    try:
        if traceback:
            # The full error, with its traceback, goes to the log file (masked there); the line below is the short one.
            log.error("Unexpected error in %s", where, exc_info=(type(error), error, error.__traceback__))
        else:
            from engine.app_log import log_place

            log_place(log, f"Unexpected error in {where} again", error, level=logging.ERROR)
        try:
            hide = masker_for(ws, store, cfg, env)
        except Exception:  # the store may be what failed: the shape-based masking still applies
            hide = Masker(folders=tuple(known_folders(ws, cfg)))
        at = (now or datetime.now(UTC)).isoformat()
        kind = type(error).__name__
        path = ws.private_dir / FILE
        keep = max(1, cfg.ui.feedback_problem_max * KEEP_FACTOR)
        with changing(path):
            try:
                lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            except OSError:
                lines = []
            count, first = 1, at
            for n, text in enumerate(lines):
                try:
                    row = json.loads(text)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("where") == where and row.get("type") == kind:
                    count = int(row.get("count") or 1) + 1
                    first = str(row.get("first") or row.get("at") or at)
                    del lines[n]
                    break
            line = {
                "at": at,
                "first": first,
                "count": count,
                "where": where,
                "type": kind,
                "message": _cut(hide_message(kind, cut_first(str(error), TEXT_LIMIT), hide, code_words(error))),
            }
            lines.append(json.dumps(line, sort_keys=True))
            write_whole(path, "\n".join(lines[-keep:]) + "\n", mode=0o600)
    except Exception as err:  # a failure to report a failure must never be a second one
        from engine.app_log import log_place

        log_place(log, "Couldn't keep a line about an error", err)


def _app_lines(ws: Any) -> list[dict[str, Any]]:
    try:
        raw = (ws.private_dir / FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    lines = []
    for text in raw:
        try:
            row = json.loads(text)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("at"), str):
            lines.append(row)
    return lines


# --- gathering ------------------------------------------------------------------------------------------------------


def _at(text: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _shown(value: Any) -> str:
    return "yes" if value is True else "no" if value is False else str(value)


def _request_settings(cfg: Any, name: str | None) -> dict[str, str]:
    """The account's request settings that decide what a call sends."""
    provider = cfg.ai.providers.get(name or "")
    if provider is None or provider.agent is not None:
        return {}
    out = {
        "send_temperature": _shown(provider.send_temperature),
        "json_mode": _shown(provider.json_mode),
        "max_tokens_param": provider.max_tokens_param,
    }
    if provider.effort_param:
        out["effort_param"] = provider.effort_param
    return out


def _account(cfg: Any, name: str | None, version: Callable[[str], str | None]) -> dict[str, Any]:
    provider = cfg.ai.providers.get(name or "")
    if provider is None:
        return {}
    return {
        "service": provider.kind or provider.adapter,
        "adapter": provider.adapter,
        "program_version": version(name or "") if provider.adapter == "cli-agent" else None,
    }


def default_program_version(cfg: Any) -> Callable[[str], str | None]:
    """Reads an agent account's program version from the program itself (reused for a few minutes)."""

    def read(name: str) -> str | None:
        from engine.ai import matrix
        from engine.ai.adapters import make_adapter

        try:
            return matrix.current_program_version(cfg, name, make_adapter)
        except Exception:  # a program that can't say its version leaves it blank
            return None

    return read


def recent(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime,
    *,
    masker: Masker | None = None,
    program_version: Callable[[str], str | None] | None = None,
    env: Mapping[str, str] | None = None,
) -> list[Problem]:
    """The failures of the last `ui.feedback_problem_days` days, newest first, at most `ui.feedback_problem_max`, each
    naming the error's kind and status, never its text. Empty when there were none."""
    hide = masker or masker_for(ws, store, cfg, env)
    version = program_version or default_program_version(cfg)
    since = now - timedelta(days=cfg.ui.feedback_problem_days)
    found = [*_failed_runs(store, cfg, since, version), *_failed_reads(store, cfg, since)]
    found += _stopped_requests(store, since, hide)
    found += _failed_checks(ws, cfg, since, version)
    found += _app_problems(ws, since)
    found = grouped(found)
    found.sort(key=lambda p: p.at, reverse=True)
    return found[: cfg.ui.feedback_problem_max]


def grouped(found: list[Problem]) -> list[Problem]:
    """The same failure counted once: problems alike in all but their time are one, with how many there were, the
    newest time as `at` and the earliest as `first`, so the most offered are that many different failures."""
    from dataclasses import replace

    out: dict[tuple[Any, ...], Problem] = {}
    for p in found:
        key = (
            p.doing,
            p.what,
            p.service,
            p.adapter,
            p.program_version,
            tuple(sorted(p.params.items())),
            p.status,
            p.error_kind,
            p.text,
        )
        earlier = out.get(key)
        start = p.first or p.at
        if earlier is None:
            out[key] = replace(p, first=start)
            continue
        out[key] = replace(
            earlier,
            at=max(earlier.at, p.at),
            first=min(earlier.first or earlier.at, start),
            count=earlier.count + p.count,
        )
    return list(out.values())


def _failed_runs(store: Any, cfg: Any, since: datetime, version: Callable[[str], str | None]) -> list[Problem]:
    out = []
    for stored in store.read().since("run", "started_at", since.date().isoformat()):
        run = stored.data
        when = _at(run.get("started_at"))
        if when is None or when < since or run.get("outcome") == "ok" or run.get("error_kind") in NO_WORK_KINDS:
            continue
        task = cfg.ai.tasks.get(run["task"])
        tier = cfg.ai.tiers.get(run["tier"])
        params = {"tier": run["tier"], "model": run["model"]}
        if task is not None:
            params["temperature"] = str(task.temperature)
            params["max_output"] = str(task.max_output)
        if tier is not None and tier.effort:
            params["effort"] = tier.effort
        params.update(_request_settings(cfg, run["provider"]))
        detail = run.get("error_detail") or ""
        # The status is read from the error; its words stay on the run, never in the line.
        out.append(
            Problem(
                at=when,
                doing="task",
                what=run["task"],
                params=params,
                status=status_of(detail),
                error_kind=run.get("error_kind") or run.get("outcome"),
                **_account(cfg, run["provider"], version),
            )
        )
    return out


def _stopped_requests(store: Any, since: datetime, hide: Masker) -> list[Problem]:
    """Requests stopped for the person after their return rounds: one line each naming, for every round sent back or
    refused, the checks that found it. The reasons' words stay on the request: they can quote the answer, which leaves
    only when the person includes it."""
    out = []
    for stored in store.read().since("request", "created_at", since.date().isoformat()):
        req = stored.data
        rounds = req.get("stopped_rounds") or []
        when = _at(req.get("created_at"))
        if req.get("state") not in ("needs_you", "failed") or not rounds or when is None:
            continue
        text = "; ".join(
            f"try {r.get('attempt', 1)}, round {r['round']}: sent back by "
            + (", ".join(r.get("checks") or []) or "a check")
            for r in rounds
        )
        out.append(
            Problem(at=when, doing="task", what=req.get("task"), error_kind="stopped", text=_cut(hide(text), 2000))
        )
    return out


@dataclass(frozen=True)
class SentBack:
    """How one kind of work's requests went over the report's days: counts, and the names of the checks that sent
    answers back with how many answers each one did. No word of a request, an answer or a reason."""

    what: str
    read: int
    once: int
    more: int
    stronger: int
    checks: tuple[tuple[str, int], ...]


#: The shape of a check's own name (an add-on's has its add-on's name in front); anything else is counted unnamed.
_CHECK_NAME = re.compile(r"[a-z][a-z0-9]*(?:[-_./][a-z0-9]+)*")
#: What a check whose name isn't shaped like one is counted under.
UNNAMED_CHECK = "other"


def sent_back(store: Any, cfg: Any, now: datetime) -> list[SentBack]:
    """For the last `ui.feedback_problem_days` days and each kind of work, busiest first: how many requests were read,
    how many were sent back once and more than once, how many went to the stronger model, and which checks sent answers
    back. Requests that ended well count like those that stopped. A request nothing has worked on yet isn't counted."""
    since = now - timedelta(days=cfg.ui.feedback_problem_days)
    day = since.date().isoformat()
    tiers: dict[str, set[str]] = {}
    for stored in store.read().since("run", "started_at", day):
        run = stored.data
        if run.get("request") and not run.get("no_work") and run.get("error_kind") not in NO_WORK_KINDS:
            tiers.setdefault(run["request"], set()).add(run["tier"])
    counts: dict[str, Counter[str]] = {}
    checks: dict[str, Counter[str]] = {}
    for stored in store.read().since("request", "created_at", day):
        req = stored.data
        when, what = _at(req.get("created_at")), req.get("task")
        used = tiers.get(stored.id)
        if when is None or when < since or used is None or what not in cfg.ai.tasks:
            continue
        mine = counts.setdefault(what, Counter())
        rounds = req.get("stopped_rounds") or []
        mine["read"] += 1
        mine["once"] += len(rounds) == 1
        mine["more"] += len(rounds) > 1
        mine["stronger"] += any(
            (tier := cfg.ai.tiers.get(name)) is not None and tier.escalate_to in used - {name} for name in used
        )
        for r in rounds:
            named = {name if _CHECK_NAME.fullmatch(name) else UNNAMED_CHECK for name in r.get("checks") or []}
            checks.setdefault(what, Counter()).update(named or {UNNAMED_CHECK})
    return [
        SentBack(
            what=what,
            read=mine["read"],
            once=mine["once"],
            more=mine["more"],
            stronger=mine["stronger"],
            checks=tuple(sorted(checks.get(what, Counter()).items(), key=lambda c: (-c[1], c[0]))),
        )
        for what, mine in sorted(counts.items(), key=lambda c: (-c[1]["read"], c[0]))
    ]


def last_stopped_answer(store: Any, cfg: Any, now: datetime) -> tuple[datetime, str] | None:
    """The assistant's kept last answer of the newest request that stopped for the person, made within the report's
    window (`ui.feedback_problem_days`), with when that request was made; none when no stopped request holds one.
    The text is as kept: it is the person's own material, so it is never part of the problem lines and is offered
    only as a choice the person makes."""
    since = now - timedelta(days=cfg.ui.feedback_problem_days)
    newest: tuple[datetime, str, str] | None = None
    for stored in store.read().since("request", "created_at", since.date().isoformat()):
        req = stored.data
        when = _at(req.get("created_at"))
        answer = req.get("stopped_answer")
        if req.get("state") not in ("needs_you", "failed") or not answer or when is None or when < since:
            continue
        if newest is None or (when, stored.id) >= (newest[0], newest[1]):
            newest = (when, stored.id, answer)
    return None if newest is None else (newest[0], newest[2])


def private_material(store: Any, cfg: Any, now: datetime) -> list[str]:
    """What can carry the assistant's or a service's words, from the report's window (`ui.feedback_problem_days`):
    requests' kept answers and their rounds' reasons, and failed runs' error text. A report line that holds any of it is
    sent as removed (`report_send.without_private`); the answer leaves only as its own previewed block."""
    since = now - timedelta(days=cfg.ui.feedback_problem_days)
    out: list[str] = []
    for stored in store.read().since("request", "created_at", since.date().isoformat()):
        req = stored.data
        out += [req.get("stopped_answer") or ""]
        out += [reason for r in req.get("stopped_rounds") or [] for reason in r.get("reasons") or []]
    for stored in store.read().since("run", "started_at", since.date().isoformat()):
        out += [stored.data.get("error_detail") or ""]
    return [text for text in out if text]


def _failed_reads(store: Any, cfg: Any, since: datetime) -> list[Problem]:
    connectors = {s.id: s.connector for s in cfg.watch.sources}
    out = []
    for stored in store.read().since("watch_run", "started_at", since.date().isoformat()):
        run = stored.data
        when = _at(run.get("started_at"))
        if when is None or when < since or run.get("outcome") != "failed":
            continue
        text = run.get("error") or ""
        out.append(
            Problem(
                at=when,
                doing="source_read",
                what=connectors.get(run["source"]),
                status=status_of(text),
                error_kind=run.get("error_kind"),
            )
        )
    return out


def _failed_checks(ws: Any, cfg: Any, since: datetime, version: Callable[[str], str | None]) -> list[Problem]:
    from engine.ai.smoke import last_test

    test = last_test(ws)
    when = _at(test.get("at")) if test else None
    if test is None or when is None or when < since:
        return []
    out: list[Problem] = []
    seen: set[tuple[Any, ...]] = set()
    for result in test.get("results") or []:
        if not isinstance(result, dict) or result.get("ok") or result.get("offline") or not result.get("provider"):
            continue
        name = result["provider"]
        provider = cfg.ai.providers.get(name)
        ref = str(result.get("ref") or "")
        model_key = ref.partition("/")[2]
        params = {"tier": str(result.get("tier") or "")}
        if provider is not None and model_key:
            params["model"] = provider.models.get(model_key, model_key)
        found = result.get("params") or []
        for label, value in zip(("task", "temperature", "max_output", "effort"), found, strict=False):
            if label != "task":
                params[label] = str(value)
        params.update(_request_settings(cfg, name))
        raw = str(result.get("error_detail") or result.get("detail") or "")
        problem = Problem(
            at=when,
            doing="account_check",
            what=str(result.get("part") or "call"),
            params=params,
            status=status_of(raw),
            error_kind=result.get("error_kind") or None,
            **_account(cfg, name, version),
        )
        key = (name, problem.what, problem.error_kind, problem.status, tuple(sorted(params.items())))
        if key not in seen:
            seen.add(key)
            out.append(problem)
    return out


def _app_problems(ws: Any, since: datetime) -> list[Problem]:
    out = []
    for row in _app_lines(ws):
        when = _at(row.get("at"))
        if when is None or when < since:
            continue
        try:
            count = max(1, int(row.get("count") or 1))
        except (TypeError, ValueError):
            count = 1
        out.append(
            Problem(
                at=when,
                doing="app",
                what=str(row.get("where") or "") or None,
                error_kind=str(row.get("type") or "") or None,
                count=count,
                first=_at(row.get("first")) or when,
            )
        )
    return out
