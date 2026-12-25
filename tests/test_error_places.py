"""Where real input meets a reader or an add-on, a failure leaves its place in the code behind (S-1841): the error's
type and the frames of the app's own code (or the add-on's), never its message; and a fine file is never called damaged
because of the app's own fault."""

from __future__ import annotations

import logging

import pytest

from engine import app_log, extract, problems
from engine.extract import ExtractError, Reader
from engine.extract import pdf as pdf_reader

SECRET_WORDS = "words-from-inside-the-file"


@pytest.fixture
def logged():
    """Records as the app's log file writes them: masked, with the place field."""
    lines: list[str] = []
    formatter = app_log.MaskedFormatter(problems.Masker())

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(formatter.format(record))

    handler = Keep(level=logging.DEBUG)
    root = logging.getLogger()
    root.addHandler(handler)
    before = root.level
    root.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        root.removeHandler(handler)
        root.setLevel(before)


def _buggy_reader(monkeypatch) -> None:
    def read(data, limit, bounds):
        return data.nothing  # the app's own fault: an attribute that isn't there

    original = extract.reader_for

    def reader_for(media_type: str):
        found = original(media_type)
        return Reader(found.kind, found.media_types, read) if found is not None else None

    monkeypatch.setattr(extract, "reader_for", reader_for)


def test_a_readers_own_fault_is_never_called_damaged_and_its_place_is_logged(monkeypatch, logged):
    _buggy_reader(monkeypatch)
    with pytest.raises(ExtractError) as caught:
        extract.read_file(SECRET_WORDS.encode(), "notes.md", "text/markdown", max_chars=1000, max_bytes=10_000)
    assert "damaged" not in caught.value.reason
    assert caught.value.reason == extract.COULDNT_READ
    assert isinstance(caught.value.__cause__, AttributeError)  # the cause is kept for whoever logs it
    found = [line for line in logged if "AttributeError at" in line]
    assert len(found) == 1, logged
    assert "tests/test_error_places.py" not in found[0] or "in read" in found[0]
    assert "engine/extract/__init__.py:" in found[0] and "in read_file" in found[0]
    assert SECRET_WORDS not in "\n".join(logged)


def test_a_file_the_library_cant_parse_is_still_called_damaged(logged):
    with pytest.raises(ExtractError) as caught:
        extract.read_file(b"%PDF-1.4 not really a pdf", "a.pdf", "application/pdf", max_chars=1000, max_bytes=10_000)
    assert caught.value.reason == pdf_reader.DAMAGED
    assert any(" at " in line and "engine/extract/pdf.py:" in line for line in logged), logged


def test_the_helper_process_reports_the_place_of_a_fault_it_couldnt_contain(monkeypatch):
    from engine.extract import bounded

    def boom(*_args):
        raise ValueError(SECRET_WORDS)

    monkeypatch.setattr(bounded, "_read_here", boom)
    reply = bounded._answer(("args",))
    assert reply[0] == "error" and "damaged" not in reply[1]
    assert reply[3].startswith("ValueError at ") and SECRET_WORDS not in reply[3]


def test_a_fault_in_the_helper_process_is_logged_by_the_app_with_its_place(logged):
    """The real helper, given bounds that aren't bounds: the app's own reading code fails there, not the file."""
    from engine.extract import fixtures
    from engine.extract.bounded import read_bounded

    with pytest.raises(ExtractError) as caught:
        read_bounded(
            fixtures.pdf(SECRET_WORDS),
            f"{SECRET_WORDS}.pdf",
            "application/pdf",
            max_chars=1000,
            max_bytes=100_000,
            seconds=30,
            memory_mb=1000,
            bounds="not bounds",
        )
    assert caught.value.reason == extract.COULDNT_READ
    found = [line for line in logged if "engine/extract/pdf.py:" in line and "in read_pdf" in line]
    assert len(found) == 1 and "AttributeError at" in found[0], logged
    assert SECRET_WORDS not in "\n".join(logged)


def test_a_file_is_not_named_when_no_helper_process_could_be_started(monkeypatch, logged):
    from engine.extract import bounded

    def none(*_args):
        raise bounded._NoHelper

    monkeypatch.setattr(bounded._reader, "read", none)
    limits = {"max_chars": 1000, "max_bytes": 10_000, "seconds": 5, "memory_mb": 1000}
    assert bounded.read_bounded(b"A line.", "Quillon Marsh.txt", "text/plain", **limits).text == "A line."
    assert any("no helper process" in line for line in logged) and "Quillon" not in "\n".join(logged)


@pytest.mark.parametrize(
    ("written", "kept"),
    [
        ("engine/extract/pdf.py", "engine/extract/pdf.py"),  # how the installed app names its own code
        ("engine\\extract\\pdf.py", "engine/extract/pdf.py"),
        ("json/decoder.py", "json/decoder.py"),
        ("/home/person/app/engine/extract/pdf.py", "engine/extract/pdf.py"),
        ("C:\\Users\\person\\app\\engine\\extract\\pdf.py", "engine/extract/pdf.py"),
        ("quillon/letters/run.py", "run.py"),  # not a package the app has loaded, so a folder of the person's
        ("engine/../quillon/run.py", "run.py"),
        ("C:run/x.py", "x.py"),
        ("run.py", "run.py"),
    ],
)
def test_a_code_file_named_without_a_folder_before_it_keeps_its_package(written, kept):
    import json  # noqa: F401 - a package the app has loaded

    assert app_log.short_path(written) == kept


@pytest.mark.parametrize("filed", ["engine/extract/pdf.py", "engine\\extract\\pdf.py"])
def test_a_readers_own_fault_in_the_installed_app_is_the_apps_not_the_files(monkeypatch, logged, filed):
    """The installed app's code names its files from their package on, so the innermost frame is still the app's own."""
    from engine.extract import fixtures

    scope: dict = {}
    exec(compile("def fail(*args, **more):\n    return args[0].nothing\n", filed, "exec"), scope)
    with pytest.raises(AttributeError) as caught:
        scope["fail"](1)
    assert app_log.raised_in_own_code(caught.value)
    assert app_log.error_place(caught.value).startswith("AttributeError at engine/extract/pdf.py:2 in fail")
    monkeypatch.setattr(pdf_reader, "_work", scope["fail"])
    with pytest.raises(ExtractError) as refused:
        extract.read_file(fixtures.pdf("words"), "a.pdf", "application/pdf", max_chars=1000, max_bytes=100_000)
    assert refused.value.reason == extract.COULDNT_READ
    assert any("AttributeError at engine/extract/pdf.py:2 in fail" in line for line in logged), logged


def test_an_add_ons_failed_call_and_its_turning_off_log_the_place(tmp_path, logged):
    from tests.test_addon_faults_contained import apart, kit_workspace

    ws, cfg, store = kit_workspace(tmp_path)
    try:
        host = store.plugins
        apart(host)
        try:
            raise KeyError(SECRET_WORDS)
        except KeyError as err:
            fault = err
        for _ in range(cfg.workspace.plugins.failures_before_off):
            host.failed("kit", "event record.changed", fault)
        assert not host.active("kit")
    finally:
        store.close()
    places = [line for line in logged if "KeyError at test_error_places.py:" in line]
    assert any("kit" in line and "WARNING" in line for line in places), logged
    assert any("disabled" in line and "ERROR" in line for line in places), logged


@pytest.fixture
def jobs(tmp_path):
    """A plugin host with a job whose code each test sets: `run(fault)` runs it once, two hours after the last."""
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from tests.test_plugin_api_0319 import staging_workspace

    ws, cfg, store = staging_workspace(tmp_path)
    host = store.plugins
    registrar = host.registrars["p18"]
    runs = iter(range(100))

    def run(fault) -> str:
        registrar.jobs["p18/tidy"] = replace(registrar.jobs["p18/tidy"], run=fault)
        return host.run_job("p18/tidy", datetime(2030, 3, 4, 9, 0, tzinfo=UTC) + timedelta(hours=2 * next(runs)))

    try:
        yield host, run
    finally:
        store.close()


def test_a_failing_job_logs_where_it_failed_each_time_and_when_the_add_on_is_turned_off(jobs, logged):
    host, run = jobs

    def broken(context):
        raise KeyError(SECRET_WORDS)

    for _ in range(host.cfg.workspace.plugins.failures_before_off):
        assert run(broken) == "failed"
    assert not host.active("p18")
    failed = [line for line in logged if "job p18/tidy failed" in line or "p18 disabled" in line]
    assert len(failed) == host.cfg.workspace.plugins.failures_before_off, logged
    assert all("KeyError at test_error_places.py:" in line and "in broken" in line for line in failed), failed
    assert SECRET_WORDS not in "\n".join(logged)
    assert SECRET_WORDS in host.last_job_run("p18/tidy").data["error"]  # the run's own record still says why


def test_a_job_that_breaks_its_contract_turns_the_add_on_off_and_its_run_is_kept(jobs, logged):
    from engine.plugin_api import PluginMisuse

    host, run = jobs

    def reaching(context):
        raise PluginMisuse(SECRET_WORDS)

    assert run(reaching) == "failed"
    assert not host.active("p18") and SECRET_WORDS in host.status["p18"].reason
    kept = host.last_job_run("p18/tidy")
    assert kept is not None and kept.data["outcome"] == "failed" and kept.data["error"] == SECRET_WORDS
    (off,) = [line for line in logged if "p18 disabled" in line]
    assert "PluginMisuse at test_error_places.py:" in off and "in reaching" in off
    assert SECRET_WORDS not in "\n".join(logged)


def test_a_reason_that_quotes_an_error_is_logged_with_its_place_and_without_its_words(jobs, logged):
    host, _run = jobs
    try:
        raise OSError(SECRET_WORDS)
    except OSError as err:
        host.disable("p18", f"packet for p18/notes failed: {err}")
    (line,) = [line for line in logged if "p18 disabled" in line]
    assert "packet for p18/notes failed" in line and "OSError at test_error_places.py:" in line
    host.start_again("p18")
    host.disable("p18", f"packet for p18/notes failed: {SECRET_WORDS}\nand more of {SECRET_WORDS}")  # told by a helper
    host.disable("p18", "packet for p18/notes returned something other than PacketParts")  # the host's own words
    assert "returned something other than PacketParts" in logged[-1]
    assert SECRET_WORDS not in "\n".join(logged) and SECRET_WORDS not in host.status["p18"].reason


@pytest.mark.parametrize("given", ["words", None, 3, ValueError])
def test_a_value_that_isnt_an_error_never_raises_where_a_failure_is_written_down(jobs, logged, given):
    host, _run = jobs
    host.failed("p18", "event record.changed", given)
    host.disable("p18", "event record.changed failed: words", error=given)
    app_log.log_place(logging.getLogger("engine.test"), "Something failed", given)
    assert app_log.own_frames(given) == [] and not app_log.raised_in_own_code(given)
    assert not host.active("p18") and len(logged) == 3


def test_a_channel_that_gives_no_answer_logs_where_it_failed(logged, tmp_path, demo):
    from engine.channels import FakeChannel
    from tests.test_publisher import Env

    env = Env(tmp_path, demo)
    env.use(FakeChannel(mode="timeout_after_send"))
    act_id = env.ready()
    assert env.publisher.send(act_id).status == "sending"
    found = [line for line in logged if "gave no answer for act" in line]
    env.close()
    assert len(found) == 1 and " at " in found[0] and "engine/publisher.py:" in found[0], logged
