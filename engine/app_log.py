"""The app's own log file (design 6.13): a rotating file in the workspace's private folder that a person can send with a
bug report, holding what went wrong in full detail: the time, the place in the code, and each error's traceback.

What it never holds is what the person gave the app. Every line is masked before it is written, the same way a
feedback report is (`engine.problems.mask`): keys, tokens and passwords, email addresses, file paths, the names of the
workspace's own people, projects and files, and a URL's all but its host. A traceback keeps its frames (the code's own
file, line and function) and the code on each line, and masks the error's message. The level, the size of a file and
how many files are kept are settings (`server.log_level`, `server.log_max_mb`, `server.log_files`). Nothing here is
sent anywhere: the person sends the file, or not. A traceback is written here and never shown on a screen.
"""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import re
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine import content_log, problems
from engine.state_file import write_whole

FOLDER = "logs"
FILE = "thimbleby.log"
#: The private content log beside it (`engine.content_log`), never part of a report.
CONTENT_FILE = "content.log"
#: How many content log files are kept.
CONTENT_FILES = 2
#: How long the names the workspace's records give are kept before they are read again, so a log line costs no read.
NAMES_FOR = 60.0
#: The most characters one masked line of an error's message keeps.
LINE_LIMIT = 600
#: The most errors deep a chain or a group of errors is followed.
MAX_DEPTH = 8
#: Loggers whose lines carry what the person asked for or opened (addresses with ids and tokens), never kept.
SILENT = ("uvicorn.access",)

_MARKERS = ("/site-packages/", "/engine/", "/api/", "/plugins/")
#: Where an error's frames are the app's own code or an add-on's: the frames a place names.
OWN_CODE = ("engine/", "api/", "plugins/")
#: The log record's field that holds where an error happened, written as it is: it is code, never text from outside.
PLACE = "error_place"


def log_path(ws: Any) -> Path:
    return ws.private_dir / FOLDER / FILE


def content_path(ws: Any) -> Path:
    return ws.private_dir / FOLDER / CONTENT_FILE


def short_path(path: str) -> str:
    """A code file's place without the folders of this computer: from its package on, else only its name. The installed
    app's code names its files from their package on already ("engine/extract/pdf.py"), with no folder before it: such
    a name is kept whole when what it starts with is a package the app has loaded."""
    clean = path.replace("\\", "/")
    first, slash, rest = clean.partition("/")
    packaged = slash and ":" not in first and ".." not in rest.split("/")
    if packaged and (f"{first}/" in OWN_CODE or first in sys.modules):
        return clean
    for marker in _MARKERS:
        at = clean.rfind(marker)
        if at >= 0:
            return clean[at + (len(marker) if marker == "/site-packages/" else 1) :]
    return clean.rsplit("/", 1)[-1]


def error_type(error: object) -> str:
    """An error's type as a traceback names it: its module, unless built in, then its name ("sqlite3.OperationalError",
    "KeyError")."""
    kind = type(error)
    module = getattr(kind, "__module__", "")
    return kind.__qualname__ if module in ("builtins", "__main__", "", None) else f"{module}.{kind.__qualname__}"


def _stack(error: object) -> traceback.StackSummary:
    """The frames an error went through, outermost first; none for a value that isn't an error, so a caller's mistake
    never raises where a failure is being written down."""
    return traceback.extract_tb(error.__traceback__ if isinstance(error, BaseException) else None)


def own_frames(error: object, own: tuple[str, ...] = OWN_CODE) -> list[str]:
    """Each frame of an error inside `own` (the app's packages, an add-on's), outermost first, as `file:line in
    function`: never a variable's value and never the code's text."""
    out = []
    for frame in _stack(error):
        place = short_path(frame.filename)
        if place.startswith(own):
            out.append(f"{place}:{frame.lineno} in {frame.name}")
    return out


def error_place(error: object, own: tuple[str, ...] = OWN_CODE) -> str:
    """Where an error happened, as code alone: its type, each frame in the app's own code or an add-on's, and the
    innermost frame wherever it is (a library's). Never the error's message, which can quote what was read."""
    frames = own_frames(error, own)
    stack = _stack(error)
    if stack:
        inner = stack[-1]
        last = f"{short_path(inner.filename)}:{inner.lineno} in {inner.name}"
        if not frames or frames[-1] != last:
            frames.append(last)
    return f"{error_type(error)} at " + (" < ".join(reversed(frames)) if frames else "an unknown place")


def raised_in_own_code(error: object, own: tuple[str, ...] = OWN_CODE) -> bool:
    """Whether the innermost frame of an error is the app's own code (a fault of the app), not a library's."""
    stack = _stack(error)
    return bool(stack) and short_path(stack[-1].filename).startswith(own)


def log_place(
    logger: logging.Logger,
    what: str,
    error: object = None,
    *,
    place: str | None = None,
    level: int = logging.WARNING,
    own: tuple[str, ...] = OWN_CODE,
) -> None:
    """Write that something failed and where: `what` is fixed words, and the place (`error_place`, or one found in
    another process) goes as a field of its own that the masker never touches. Never the error's message."""
    found = place if place is not None else error_place(error, own) if error is not None else ""
    logger.log(level, what, extra={PLACE: found})


class MaskedFormatter(logging.Formatter):
    """A line with its message masked and its traceback shown by place and masked message."""

    def __init__(self, hide: Callable[[str | None], str], limit: int = LINE_LIMIT) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.hide = hide
        self.limit = limit

    def _cut(self, text: str) -> str:
        return text if len(text) <= self.limit else text[: self.limit - 1] + "…"

    def format(self, record: logging.LogRecord) -> str:
        message = self._cut(self.hide(problems.cut_first(self._said(record), self.limit)))
        place = getattr(record, PLACE, None)
        if place:
            message += f": {place}"  # code only, so written as it is
        line = f"{self.formatTime(record)} {record.levelname} {record.name}: {message}"
        if record.exc_info and record.exc_info[1] is not None:
            line += "\n" + self.formatException(record.exc_info)
        return line

    def _said(self, record: logging.LogRecord) -> str:
        """The line's own words. An error among its values is written as its masked message, with what it quotes hidden
        as in a traceback: only here is it still known to be an error."""

        def said(value: Any) -> Any:
            if not isinstance(value, BaseException):
                return value
            text = problems.cut_first(str(value), self.limit)
            return problems.hide_message(error_type(value), text, self.hide, problems.code_words(value))

        if isinstance(record.args, tuple) and any(isinstance(value, BaseException) for value in record.args):
            return str(record.msg) % tuple(said(value) for value in record.args)
        return record.getMessage()

    def formatException(self, ei: Any) -> str:  # noqa: N802 - the logging module's own name
        out: list[str] = []
        self._render(traceback.TracebackException(*ei), out, 0, problems.code_words(ei[1], MAX_DEPTH))
        return "\n".join(out)

    def _render(self, found: traceback.TracebackException, out: list[str], depth: int, known: frozenset[str]) -> None:
        """One error and what led to it: each frame by place and code, and the message masked, with what it quotes
        kept only when it is a word of the code (`known`). The frames are read from the error's own record, never from
        text, so a message can't pass for code. A message of any length is cut before it is masked."""
        pad = "  " * depth
        if depth < MAX_DEPTH:
            if found.__cause__ is not None:
                self._render(found.__cause__, out, depth, known)
                out.append(f"{pad}The above exception was the direct cause of the following exception:")
            elif found.__context__ is not None and not found.__suppress_context__:
                self._render(found.__context__, out, depth, known)
                out.append(f"{pad}During handling of the above exception, another exception occurred:")
        out.append(f"{pad}Traceback (most recent call last):")
        for frame in found.stack:
            out.append(f'{pad}  File "{short_path(frame.filename)}", line {frame.lineno}, in {frame.name}')
            if frame.line:
                out.append(f"{pad}    {frame.line}")
        kind = _type_name(found)
        text = problems.cut_first("".join(found.format_exception_only()), self.limit)
        text = text.rstrip("\n")
        # The error's type is code, written as it is; only the message after it is masked. A fault in the text of code
        # has its place before the type.
        at = 0 if text.startswith(kind) else text.find("\n" + kind) + 1
        before, message = text[:at], text[at + len(kind) :]
        lines = [problems.hide_message(kind, line, self.hide, known) for line in before.splitlines()]
        lines += (kind + problems.hide_message(kind, message, self.hide, known)).split("\n")
        out += [pad + self._cut(line) for line in lines]
        for sub in found.exceptions or ():
            if depth < MAX_DEPTH:
                self._render(sub, out, depth + 1, known)


def _type_name(found: traceback.TracebackException) -> str:
    """An error's type as a traceback names it ("sqlite3.OperationalError", "KeyError"): its module, unless built in,
    then its qualified name."""
    named = getattr(found, "exc_type_str", None)
    if isinstance(named, str):
        return named
    kind = getattr(found, "exc_type", None)
    if kind is None:
        return ""
    module = getattr(kind, "__module__", "")
    name = getattr(kind, "__qualname__", getattr(kind, "__name__", ""))
    return name if module in ("builtins", "__main__", "", None) else f"{module}.{name}"


class _Private(logging.handlers.RotatingFileHandler):
    """A rotating file only this person's account can read, each file as it is made."""

    def _open(self) -> Any:
        stream = super()._open()
        with contextlib.suppress(OSError):
            os.chmod(self.baseFilename, 0o600)
        return stream


class _Drop(logging.Filter):
    """The app's log keeps neither the silent loggers' lines nor the content log's."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.name.startswith((*SILENT, content_log.NAME))


class _Names:
    """The masker, found again at most once in `NAMES_FOR` seconds: the names records give change while the app runs."""

    def __init__(self, ws: Any, store: Any, cfg: Any) -> None:
        self.args = (ws, store, cfg)
        self.at = -NAMES_FOR
        self.masker = problems.Masker()

    def __call__(self, text: str | None) -> str:
        if time.monotonic() - self.at >= NAMES_FOR:
            # A read that fails never stops a line from being written: the masker found last time stays in use.
            with contextlib.suppress(Exception):
                self.masker = problems.masker_for(*self.args)
            self.at = time.monotonic()
        return self.masker(text)


#: Lines earlier builds wrote to the app's log that hold what the assistant or an agent said, and the head each keeps:
#: what follows the head is taken out when the log starts (`clean_earlier_lines`).
EARLIER_CONTENT = (
    re.compile(r"(the agent was stopped after \d+ seconds); it had printed: .*"),
    re.compile(r"(The assistant's answer couldn't be read after a second try): .*"),
    # A refused change's reason, which quotes the records it names; today's builds write only the fixed words below.
    re.compile(r"(Request [A-Z]+-\d+): (?!the change couldn't be kept$).*"),
)
#: How a log entry's first line starts; a line that doesn't is the rest of the entry before it.
_ENTRY_START = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
#: What stands in for the words taken out.
TAKEN_OUT = " (what it said was taken out of this log)"


def clean_earlier_lines(ws: Any) -> int:
    """Take out of the app's log files the words earlier builds wrote there that can hold the assistant's or an
    agent's output, keeping each line's head, so a report that offers the log's end never carries them. Returns how
    many lines changed; a file that can't be read or written is left as it is."""
    changed = 0
    for path in sorted(log_path(ws).parent.glob(FILE + "*")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines: list[str] = []
        cutting = False  # the entry being read had its words taken out: its further lines go too
        for line in text.split("\n"):
            if not _ENTRY_START.match(line):
                if cutting:
                    changed += 1
                    continue
                lines.append(line)
                continue
            cutting = False
            for pattern in EARLIER_CONTENT:
                found = pattern.search(line)
                if found is not None:
                    line = line[: found.start()] + found.group(1) + TAKEN_OUT
                    changed += 1
                    cutting = True
                    break
            lines.append(line)
        if "\n".join(lines) != text:
            with contextlib.suppress(OSError):
                write_whole(path, "\n".join(lines), mode=0o600)
    return changed


def install(ws: Any, cfg: Any, store: Any, *, max_bytes: int | None = None) -> logging.Handler | None:
    """Start writing the log for this workspace: the handler is on the root logger, at the configured level. Returns it
    (for `remove`), or None when the folder can't be written, which never stops the app."""
    path = log_path(ws)
    clean_earlier_lines(ws)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = _Private(
            path,
            maxBytes=max_bytes if max_bytes is not None else cfg.server.log_max_mb * 1024 * 1024,
            backupCount=max(0, cfg.server.log_files - 1),
            encoding="utf-8",
            delay=True,
        )
    except OSError:
        return None
    level = getattr(logging, cfg.server.log_level.upper())
    handler.setLevel(level)
    handler.setFormatter(MaskedFormatter(_Names(ws, store, cfg)))
    handler.addFilter(_Drop())
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)
    handler.content = _content_handler(ws, cfg, store, max_bytes)  # type: ignore[attr-defined]
    return handler


def _content_handler(ws: Any, cfg: Any, store: Any, max_bytes: int | None) -> logging.Handler | None:
    """The content log's own file: masked like the app's log, on the content logger only."""
    try:
        handler = _Private(
            content_path(ws),
            maxBytes=max_bytes if max_bytes is not None else cfg.server.log_max_mb * 1024 * 1024,
            backupCount=CONTENT_FILES - 1,
            encoding="utf-8",
            delay=True,
        )
    except OSError:
        return None
    handler.setFormatter(MaskedFormatter(_Names(ws, store, cfg), limit=content_log.LINE_LIMIT))
    content_log.log.addHandler(handler)
    if content_log.log.level == logging.NOTSET or content_log.log.level > logging.WARNING:
        content_log.log.setLevel(logging.WARNING)
    return handler


def remove(handler: logging.Handler | None) -> None:
    if handler is None:
        return
    logging.getLogger().removeHandler(handler)
    handler.close()
    content = getattr(handler, "content", None)
    if content is not None:
        content_log.log.removeHandler(content)
        content.close()
