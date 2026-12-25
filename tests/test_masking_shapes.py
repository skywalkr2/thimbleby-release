"""What a report and the app's log never carry, however a line writes it (S-1929): every shape of a path, every kind of
error that quotes what it was given, and every ordinary line that must keep its words. And no line, however long, holds
up the log or the report."""

from __future__ import annotations

import imaplib
import json
import logging
import sqlite3
import time
from collections.abc import Callable

import httpx
import pytest
import yaml
from pydantic import BaseModel, TypeAdapter

from engine import app_log, problems, report_send
from engine.config import ConfigError
from engine.mask_paths import short_ref

SCHEME, HOST = "https", "example.com"  # a URL is written in two parts, as code holds no URL
#: Words of made-up names and titles; none may be left in a masked line.
PRIVATE = (
    "quillon",
    "marsh",
    "fern",
    "hollow",
    "offer",
    "letter",
    "counsel",
    "private",
    "employer",
    "minutes",
    "neill",
)

PATHS = {
    "windows": "C:\\Users\\someone\\OneDrive - Employer Ltd\\Clients\\Fern Hollow\\offer letter.docx",
    "windows doubled": "C:\\\\Users\\\\someone\\\\Fern Hollow\\\\offer letter.docx",
    "windows turned": "C:/Users/someone/Fern Hollow/offer letter.docx",
    "mac": "/Users/someone/Documents/Private papers/letter to counsel.pdf",
    "linux": "/home/someone/Quillon Marsh/minutes of the letter.md",
    "share": "\\\\fileserver\\Fern Share\\Private folder\\minutes of the letter.docx",
    "no ending": "/Users/someone/Documents/Private papers/letter to counsel",
    "windows with no ending": "C:\\Users\\someone\\Fern Hollow\\offer to Quillon Marsh",
    "folder": "/Users/someone/Quillon Marsh/",
    "dots": "/Users/someone/St.Marsh files/offer v1.2 for Quillon",
    "home": "~/Private papers/offer letter.docx",
    "known folder": "<workspace>/Private papers/offer letter.docx",
    "comma": "/Users/someone/Fern, Hollow and Co/offer letter.xlsx",
    "brackets": "/Users/someone/Fern Hollow (Ltd)/offer letter (final).docx",
    "apostrophes": "/Users/someone/O'neill's papers/offer letter.docx",
    "capitals": "/Users/someone/Fern Hollow/OFFER LETTER.DOCX",
    "file link": "file:///Users/someone/Fern Hollow/offer letter.docx",
    "shortened word": "/Users/someone/Employer Ltd. Clients/Fern Hollow/offer letter.docx",
    "another top folder": "/data/Fern Hollow/offer letter.docx",
    "no top folder": "Clients/Fern Hollow/offer letter.docx",
    "windows with no top folder": "Clients\\Fern Hollow\\offer letter.docx",
    "a database": "/Users/someone/Fern Hollow/Quillon Marsh.sqlite",
    "small letters": "/users/quillon marsh/documents/fern/offer letter",
    "all capitals": "/USERS/QUILLON MARSH/FERN HOLLOW/OFFER LETTER",
    "a program's folder": "/Applications/Quillon Marsh Tools/offer letter",
    "the disk's own name": "/System/Volumes/Data/Users/Quillon Marsh/offer letter",
    "a top folder of any name": "/Work/Quillon Marsh/Fern Hollow/offer letter",
    "a temporary folder": "/private/var/folders/x1/Fern Hollow/offer letter",
    "a file link with no ending": "file:///Users/Quillon Marsh/Fern Hollow/offer letter",
    "windows in small letters": "c:\\users\\quillon marsh\\offer letter",
    "windows, a long path": "\\\\?\\C:\\Users\\Quillon Marsh\\offer letter.docx",
    "windows, a short name": "C:\\Users\\QUILLO~1\\Fern Hollow\\offer.docx",
    "a share with no ending": "\\\\server\\Team Share\\Quillon Marsh",
    "a dash and a company": "/Users/someone/OneDrive - Employer Ltd/Fern offer",
    "a company's mark": "/Users/someone/Fern & Hollow/offer, final/letter to counsel.pdf",
    "another alphabet": "/Users/someone/Фёдор Marsh/offer 📄 letter.pdf",
    "short words": "Quillon Notes/offer to do.md",
    "a name alone": "Fern offer 2030.xlsx",
    "a name that joins": "Letter to counsel.pdf",
    "a link with no scheme": f"calendar.{HOST}/ical/quillon%40{HOST}/private-abc4def/offer",
}

#: How a line writes a path, and the words round it that must stay.
AROUND = {
    "ends the line": ("Couldn't open {}", ["Couldn't open "]),
    "ends the sentence": ("Couldn't open {}.", ["Couldn't open ", "."]),
    "another sentence after": ("Couldn't open {}. It is locked.", ["Couldn't open ", ". It is locked."]),
    "a colon after": ("{}: No such file", [": No such file"]),
    "a line number": ("Fault in {}:12", ["Fault in ", ":12"]),
    "a line and a column": ("Fault in {}:12:5: bad", ["Fault in ", ":12:5: bad"]),
    "a line in brackets": ("Fault in {}(12)", ["Fault in ", "(12)"]),
    "a line in words": ("Fault in {}, line 12, column 3", ["Fault in ", ", line 12, column 3"]),
    "backticks": ("Couldn't open `{}` again", ["Couldn't open `", "` again"]),
    "quotes": ("Couldn't open '{}' again", ["Couldn't open '", "' again"]),
    "double quotes": ('Couldn\'t open "{}" again', ["Couldn't open \"", '" again']),
    "curly quotes": ("Couldn't open “{}” again", ["Couldn't open “", "” again"]),
    "brackets": ("It failed ({}) again", ["It failed (", ") again"]),
    "square brackets": ("It failed [{}] again", ["It failed [", "] again"]),
    "words after": ("{} couldn't be read because it is locked", [" couldn't be read because it is locked"]),
    "two paths": ("moved {0} to {0}", ["moved ", " to "]),
    "an arrow": ("{0} -> {0}", [" -> "]),
    "a value": ("path={}, size=3", ["path=", ", size=3"]),
    "json": ('{{"path": "{}", "size": 3}}', ['{"path": "', '", "size": 3}']),
    "straight after a colon": ("reading:{}", ["reading:"]),
    "pointed brackets": ("It failed <{}> again", ["It failed <", "> again"]),
    "a count after": ("Read {} after 3 tries", ["Read ", " after 3 tries"]),
}


def left(text: str) -> list[str]:
    """The private words still in a text."""
    return [word for word in PRIVATE if word in text.lower()]


@pytest.mark.parametrize("shape", list(PATHS))
def test_no_part_of_a_path_is_left_however_the_line_writes_it(shape):
    for around, (line, kept) in AROUND.items():
        text = line.format(PATHS[shape])
        masked = problems.mask(text)
        assert not left(masked), (around, masked)
        assert problems.PATH in masked, (around, masked)
        assert all(words in masked for words in kept), (around, masked)
        # A log line is masked when it is written and again when it goes in a report.
        assert problems.mask(masked) == masked, around


def test_a_files_name_with_no_folder_is_hidden_where_its_ending_says_it_is_one():
    assert problems.mask("couldn't read 'Quillon offer letter.docx' today") == "couldn't read '<path>' today"
    assert problems.mask("couldn't read quillon-offer.pdf today") == "couldn't read <path> today"


def test_a_path_with_a_line_break_inside_its_quotes_is_hidden_whole():
    masked = problems.mask("Couldn't open '/home/someone/Fern\nHollow offer' again")
    assert masked == "Couldn't open '<path>' again"


def test_the_words_after_an_unquoted_path_stay():
    line = (
        "The first backup wasn't made: wrote 3/4 of {}/2030-03-04.zip in 1.5 seconds (2.5 MB) then failed at"
        " engine/backup.py:310 in run"
    )
    folder = "/Volumes/Fern Hollow/Quillon"
    kept = problems.mask(line.format(folder), folders=((folder, problems.BACKUP),))
    assert kept == line.format("<backup>").replace("/2030-03-04.zip", "/<path>")
    line = "unable to open database file {} after 3 times in 1.5 seconds (engine.storage.store)"
    assert problems.mask(line.format("/home/Quillon Marsh/x/thimbleby.db")) == line.format("<path>")


SECRET = "fern4secret"


@pytest.mark.parametrize(
    ("line", "kept"),
    [
        ("InvalidTokenError: {s} was refused", "InvalidTokenError: <secret> was refused"),
        ("a server said password {s} refused", "a server said password <secret> refused"),
        ("the password is {s}.", "the password is <secret>"),
        ("the token '{s}' ended", "the token '<secret>' ended"),
        ("couldn't reach mail01.internal.hollow.com on port 993", "couldn't reach <address> on port 993"),
        ("couldn't reach imap.hollow.com on port 993", "couldn't reach <address> on port 993"),
        ("couldn't reach smtp.hollow.de: timed out", "couldn't reach <address>: timed out"),
        ("couldn't reach calendar.hollow.com: timed out", "couldn't reach <address>: timed out"),
        ("fern-laptop.local refused it", "<address> refused it"),
        ("the service refused sk_live_abc123.def456ghi789.jkl012", "the service refused <secret>"),
        ("Subject: Fern offer", "Subject: <name>"),
        ("folder Clients/Fern Hollow does not exist", "folder <path> does not exist"),
    ],
)
def test_a_key_a_computers_name_and_a_mails_subject_are_hidden_in_any_line(line, kept):
    masked = problems.mask(line.format(s=SECRET))
    assert masked == kept and problems.mask(masked) == masked


@pytest.mark.parametrize(
    "line",
    [
        "The request took 12.5 seconds and was tried again.",
        "GET /api/people/3 answered 404 in 12 ms",
        "Plugin kit: job kit/nightly failed (2 of 3 before it is turned off)",
        "read 12/40 items and/or 3 folders on 2030/03/04",
        "I/O error on n/a drive: 3/4 done",
        "Unexpected error in processing a request",
        "Started: 0.9.1 (build 82), installed app, Python 3.13.1, 4 add-ons",
        "The answer was text/html; charset=utf-8, not application/json",
        "the helper process that reads files didn't start: [Errno 11] Resource temporarily unavailable",
        "AttributeError: 'NoneType' object has no attribute 'data'",
        "TypeError: run() missing 1 required positional argument: 'now'",
        '  File "engine/extract/office.py", line 180, in _screen',
        "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0) at json/decoder.py:355 in raw_decode",
        "xml.etree.ElementTree.ParseError: not well-formed (invalid token): line 1, column 4",
        "xml/etree/ElementTree.py:1720 in close < engine/extract/office.py:219 in events",
        "engine/ai/adapters/base64_v2.py:12 in run < engine/worker.py:300 in _step",
        "2030-03-04 10:00:00,123 WARNING engine.worker: scheduled backup failed 5 times in a row",
        "HTTP/1.1 503 Service Unavailable (retry-after: 30)",
        f"See {SCHEME}://{HOST} for more, e.g. the status page.",
        "settings watch.yaml and ui.yaml were read; storage.sync.folder is empty",
        "wrote ~/<path> and <workspace>/<path> in 3 s",
        "Couldn't write <path>: No space left on device",
        "Watching <workspace> for changes",
        "REQ-20300304-0007 and ACT-0042 waited; ai.tasks.extract_from_mail.max_output is 4096",
        "0.1.0 on 12/22/2030 in America/New_York, multipart/alternative over TCP/IP, INBOX/4521",
        "thimbleby.app answered 429 after 1.5 seconds",
        '  File "httpcore/_sync/http11.py", line 136, in handle_request',
        '  File "worker.py", line 3, in run',
        "the token limit is 4096 and the password was refused",
        "TokenError: 4096 is over the limit",
        "a threading.local and engine.storage.store were read",
        "GET /api/people and /api/projects/3 answered 200 and/or 404",
        "the folder is empty and/or gone",
    ],
)
def test_an_ordinary_line_keeps_every_word(line):
    assert problems.mask(line) == line


# ---- an error's message ----------------------------------------------------------------------------------------------

#: What each error below was given, read from data so no word of it is a word of this file's code.
GIVEN = json.loads(
    '["Quillon Marsh", "quillon", "Quillon", "quillon.marsh", "quillon_marsh", "Neill\'s offer", "offer letter.docx",'
    ' "offer letter", "quillon.marsh.Contract2030"]'
)


def _of(kind: type[BaseException], text: str = "{}") -> Callable[[str], None]:
    def fail(value: str) -> None:
        raise kind(text.format(value))

    return fail


class InvalidTokenError(Exception):
    """An error whose name says what its message holds."""


def _checked(value: str) -> None:
    class Item(BaseModel):
        counts: dict[str, int]

    Item(counts={value: value})


def _missing(value: str) -> None:
    {}[value]


def _missing_pair(value: str) -> None:
    {}[(value, 3)]


ERRORS: dict[str, Callable[[str], object]] = {
    "a missing key": _missing,
    "a missing key of two": _missing_pair,
    "not a number": int,
    "a file that isn't there": open,
    "an attribute": lambda value: getattr(3, f"{value} of"),
    "a value in quotes": _of(ValueError, "no reader for '{}' here"),
    "a value in double quotes": _of(RuntimeError, 'no reader for "{}" here'),
    "a value as input": _of(ValueError, "Input should be a number [type=int, input_value='{}', input_type=str]"),
    "a check of a value under a name": _checked,
    "a check of a list": lambda value: TypeAdapter(list[int]).validate_python([{"who": value}]),
    "a server's words": lambda value: _of(imaplib.IMAP4.error)(repr(f"no folder for {value}".encode())),
    "a file's own text": lambda value: yaml.safe_load(f"a: 1\nname: {value}: 3\n"),
    "a later line": _of(RuntimeError, "It stopped here:\n{} wrote this\nand of {}".replace("{}", "{0}")),
    "a chain": lambda value: _chained(value),
    "a group": lambda value: _grouped(value),
}


def _chained(value: str) -> None:
    try:
        _missing(value)
    except KeyError as err:
        raise ValueError(f"'{value}' wasn't found") from err


def _grouped(value: str) -> None:
    raise ExceptionGroup("two failed", [KeyError(value), ValueError(f"'{value}'")])


def _caught(run: Callable[[], object]) -> BaseException:
    try:
        run()
    except Exception as err:
        return err
    raise AssertionError("nothing was raised")


def _said(error: BaseException) -> str:
    """The error as a line that names it in its own words has it."""
    record = logging.LogRecord("engine.x", logging.WARNING, __file__, 1, "It failed: %s", (error,), None)
    return app_log.MaskedFormatter(problems.Masker()).format(record)


def _logged(error: BaseException, masker: Callable | None = None) -> str:
    info = (type(error), error, error.__traceback__)
    record = logging.LogRecord("engine.x", logging.ERROR, __file__, 1, "failed", None, info)
    return app_log.MaskedFormatter(masker or problems.Masker()).format(record)


@pytest.mark.parametrize("error", list(ERRORS))
@pytest.mark.parametrize("given", GIVEN)
def test_what_an_error_quotes_is_in_neither_the_log_nor_the_report(error, given):
    raised = _caught(lambda: ERRORS[error](given))
    logged = _logged(raised)
    assert not left(logged), logged
    assert type(raised).__name__ in logged and "test_masking_shapes.py" in logged
    assert not left(_said(raised)), _said(raised)
    sent = report_send.details_text("", error=raised)
    assert not left(sent), sent
    assert sent.startswith(type(raised).__name__ + ": ")


@pytest.mark.parametrize(
    ("message", "kept"),
    [
        ("couldn't invite Quillon Marsh again", "couldn't invite <name> again"),
        ("message Lunch with Quillon Marsh-Hollow refused", "message Lunch with <name> refused"),
        ("fern4secret was refused", "<secret> was refused"),
        ("the calendar said Too Many Requests", "the calendar said Too Many Requests"),
    ],
)
def test_a_name_and_a_key_nobody_told_the_app_of_are_hidden_in_an_errors_message(message, kept):
    raised = _caught(lambda: _of(InvalidTokenError)(message))
    assert _logged(raised).endswith(f"InvalidTokenError: {kept}")
    assert _said(raised).endswith(f"It failed: {kept}")
    assert report_send.exception_lines(raised)[0] == f"InvalidTokenError: {kept}"


def test_what_a_service_answered_and_which_field_a_check_refused_stay_readable():
    request = httpx.Request("GET", f"{SCHEME}://{HOST}/quillon?key={SECRET}")
    refused = _said(_caught(httpx.Response(429, request=request).raise_for_status))
    assert f"Client error '429 Too Many Requests' for url '{SCHEME}://{HOST}'" in refused and not left(refused)
    wrong = _said(_caught(lambda: _checked(GIVEN[0])))
    assert "1 validation error for Item\ncounts.<name>\n" in wrong and "type=int_parsing" in wrong and not left(wrong)
    unread = _said(_caught(lambda: yaml.safe_load(f"a: 1\nname: {GIVEN[1]}: 3\n")))
    assert "mapping values are not allowed here" in unread and "line 2, column 14" in unread and not left(unread)


def test_every_line_of_the_apps_own_error_stays():
    raised = _caught(lambda: _of(ConfigError)("ui.yaml can't be used:\n  theme: pick one of the list"))
    assert _said(raised).endswith("ui.yaml can't be used:\n  theme: pick one of the list")


@pytest.mark.parametrize("given", GIVEN)
def test_a_missing_key_an_earlier_build_wrote_is_hidden_when_the_log_goes_in_a_report(given):
    assert not left(report_send.details_text(f"KeyError: {given!r}"))


def test_words_of_the_code_stay_readable_in_an_errors_message():
    """A key the code itself asks for, an attribute, a module and a table say where the fault is; none is a person's."""
    assert _logged(_caught(lambda: {}["thread_id"])).splitlines()[-1] == "KeyError: 'thread_id'"
    assert report_send.exception_lines(_caught(lambda: {}["thread_id"])) == ["KeyError: 'thread_id'"]
    gone = _logged(_caught(lambda: None.data)).splitlines()[-1]  # type: ignore[attr-defined]
    assert gone == "AttributeError: 'NoneType' object has no attribute 'data'"
    connection = sqlite3.connect(":memory:")
    try:
        table = _logged(_caught(lambda: connection.execute("select 1 from places")))
    finally:
        connection.close()
    assert table.splitlines()[-1] == "sqlite3.OperationalError: no such table: places"


# ---- a line of any length --------------------------------------------------------------------------------------------

MB = 1_000_000
#: Shapes that a pattern which tries again from the middle of a run would read once for each of its characters.
LONG = [
    "a",
    "a1",
    "a.",
    "a-",
    "a ",
    " ",
    "\n",
    "/",
    "\\",
    "a@",
    "@",
    "token",
    "token ",
    "key-",
    "/home/a ",
    "'/home/a ",
    "/home/a,",
    "~/",
    "a.docx ",
    "(",
    ")",
    "'a",
    "KeyError: 'a ",
    "h://a ",
    "-----BEGIN ",
    "İ",
    "1:",
    "bearer ",
    "b'a",
    "/tmp/a one two three four five six seven ",
    "3f1c9a52-7d0e-4b6a-9c21-5e8f0a7b6d43-",
    "/ ' \" a/",
    "Fern a ",
    "mail.a.b",
    "folder a B/",
    "Fern to a.pdf ",
    "'/tmp/a\n",
]


@pytest.mark.parametrize("unit", LONG)
def test_a_megabyte_of_any_shape_is_masked_in_under_a_second(unit):
    text = (unit * (MB // len(unit) + 1))[:MB]
    names = frozenset({"Quillon Marsh", "İnci Hollow"})
    formatter = app_log.MaskedFormatter(problems.Masker(names=names))
    record = logging.LogRecord("engine.x", logging.ERROR, __file__, 1, "%s", (text,), None)
    error = _caught(lambda: _of(ValueError)(text))
    for run in (
        lambda: report_send.details_text(text, masker=problems.Masker(names=names)),
        lambda: report_send.details_text("", error=error),
        lambda: formatter.format(record),
        lambda: _logged(error),
    ):
        # The best of three: a busy computer slows one go, and a shape that takes too long takes it every time.
        assert min(_spent(run) for _ in range(3)) < 1.0


def _spent(run) -> float:
    started = time.process_time()
    run()
    return time.process_time() - started


def test_a_long_line_is_cut_between_words_so_half_an_address_or_half_a_name_never_shows():
    formatter = app_log.MaskedFormatter(problems.Masker())
    reach = formatter.limit * problems.READ_FACTOR
    for given in ("quillon.marsh@example.com", "/home/someone/Quillon Marsh/offer letter"):
        for back in range(1, len(given)):
            filler = "/tmp/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.log "
            start = (filler * (reach // len(filler) + 1))[: reach - back - 1] + " "
            record = logging.LogRecord("engine.x", logging.ERROR, __file__, 1, "%s", (start + given,), None)
            assert not left(formatter.format(record)), back


# ---- the lines that said which file or message -----------------------------------------------------------------------


@pytest.fixture
def written(caplog):
    caplog.set_level(logging.DEBUG)
    return lambda: "\n".join(f"{r.getMessage()} {getattr(r, app_log.PLACE, '')}" for r in caplog.records)


def test_a_file_that_cant_be_handed_in_is_named_in_the_log_by_a_short_mark(tmp_path, monkeypatch, written):
    from engine import capture as capture_mod
    from engine.storage import StoreError
    from engine.watch import refresh
    from tests.test_capture import NOW, SOUND, capture

    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "Quillon Marsh.m4a").write_bytes(SOUND)
    ws, cfg, store = capture(tmp_path, folder)

    def refuse(*_args, **kwargs):
        raise StoreError(f"{kwargs['name']} is too large")

    monkeypatch.setattr(capture_mod.transcribe, "hand_in", refuse)
    try:
        refresh(ws, store, cfg, "inbox", NOW)
    finally:
        store.close()
    said = written()
    assert short_ref("Quillon Marsh.m4a") in said and "couldn't be handed in" in said
    assert "StoreError at " in said and not left(said)


def test_a_message_that_cant_be_read_is_named_in_the_log_by_a_short_mark(monkeypatch, tmp_path, written):
    from engine.connectors import mailbox as mailbox_mod
    from tests.test_mail_read_guards import good, mailbox

    def refuse(*_args, **_kwargs):
        raise ValueError("Quillon Marsh")

    monkeypatch.setattr(mailbox_mod, "message_item", refuse)
    poll = mailbox(monkeypatch, tmp_path, {7: good(1)}, first_read=5)
    said = written()
    assert short_ref(poll.unreadable[0].key) in said and poll.unreadable[0].key not in said
    assert "ValueError at " in said and not left(said)
