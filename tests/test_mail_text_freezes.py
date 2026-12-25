"""Mail text that froze the app or stopped a mailbox (S-1781 to S-1785 and S-1883 to S-1886, the audit's fix checks of
the mail-text stories): one over-long character reference never stops a watched read, a long run of capital letters
or of blank lines never freezes the checks and the new-words scan, and an HTML mail with a huge style attribute or
with nested links whose text is their own address is read in a moment. Each shape is the auditor's own; the
elapsed-time limits are generous, since the shapes took seconds to minutes before."""

from __future__ import annotations

import errno
import sqlite3
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from engine import intake, packet, watch
from engine.applier import Context, Inputs, _claimant, _possessed_by, check
from engine.config import load_config
from engine.html_text import as_text, to_text
from engine.names import People
from engine.new_terms import sender_words
from engine.ops import CHANGESET
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_error_places import logged  # noqa: F401 - the app's log as it is written

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)
#: Well above what each shape takes now (hundredths of a second) and far below what it took before (seconds to minutes).
FAST = 1.5
#: The same for all the applier's checks of one action together.
EVERY_CHECK = 5.0
NEWS = yaml.safe_load((Path(__file__).parent / "fixtures" / "network" / "network.yaml").read_text(encoding="utf-8"))[
    "news_host"
]
MAIL_HOST = "example.com"
PEOPLE = fixture_records(DEMO_B, "person")
ME = next(p for p in PEOPLE if p["id"] == "PER-1")
#: Someone on file whose first name no one else has, so a bare first name resolves to them.
OTHER = next(
    p
    for p in PEOPLE
    if p["id"] != ME["id"] and sum(q["full_name"].split()[0] == p["full_name"].split()[0] for q in PEOPLE) == 1
)


def _seconds(work):
    started = time.process_time()
    result = work()
    return time.process_time() - started, result


# ---- S-1781: a 4,301-digit character reference --------------------------------------------------------------------

#: A plain-text mail that holds a tag, so it is read as markup, and a character reference too long to be a number.
LONG_REFERENCE = "Hello,\n<b>attached</b> is the plan.\n&#" + "9" * 4301 + ";\nThanks"


def test_an_over_long_character_reference_is_read_as_one_unknown_character_never_an_error():
    text = to_text(LONG_REFERENCE)
    assert "attached is the plan." in text and "Thanks" in text
    assert "9999" not in text and "\ufffd" in text
    assert "\ufffd" in as_text(LONG_REFERENCE)
    # Ordinary references read as before, also in hex and with leading zeros; one past the largest character is the
    # unknown character, as it always was.
    assert to_text("<p>&#65;&#x42;&#0000000000067;&#x0000000044;&#1114109;&#99999999;&#x1000000;</p>") == (
        "ABCD\U0010fffd\ufffd\ufffd"
    )


#: The audit's four references padded with zeros, and what each reads as.
ZEROS = {
    "zeros alone": ("&#" + "0" * 4_301 + ";", "\ufffd"),
    "a letter after 5,000 zeros": ("&#" + "0" * 5_000 + "65;", "A"),
    "a number past the last character": ("&#" + "0" * 4_294 + "1234567;", "\ufffd"),
    "no semicolon": ("&#" + "0" * 4_300 + "9 ", ""),
    "in hex": ("&#x" + "0" * 5_000 + "42;", "B"),
}


@pytest.mark.parametrize("name", sorted(ZEROS))
def test_a_character_reference_padded_with_zeros_reads_as_the_character_it_names(name):
    reference, shown = ZEROS[name]
    text = to_text(f"Hello,\n<b>attached</b> is the plan.\n[{reference}]\nThanks")
    assert "attached is the plan." in text and "Thanks" in text
    assert f"[{shown}" in text and "000" not in text


def test_a_mail_a_feed_entry_and_a_pasted_text_with_a_zero_padded_reference_are_read(mailbox):
    from engine.connectors.feed import parse

    ws, cfg, store = mailbox
    for reference, _ in ZEROS.values():
        body = f"<p>The plan {reference} is attached.</p>"
        entry = f"<item><title>Plan</title><link>https://{NEWS}/a</link><description><![CDATA[{body}]]></description></item>"
        feed = f'<?xml version="1.0"?><rss version="2.0"><channel><title>News</title>{entry}</channel></rss>'
        assert "is attached." in parse(feed.encode(), 10)[0].text
        handed = intake.hand_in(ws, store, pasted=f"From: a@{NEWS}\n\n{body}", now=NOW)
        assert "is attached." in packet.build(ws, store, cfg, handed.request, date(2030, 3, 4)).cleaned.text

    _holds(cfg)
    watch.refresh(ws, store, cfg, "m", NOW)
    _holds(cfg, *(_mail(f"z{n}", f"<p>The plan {ref} is attached.</p>") for n, (ref, _) in enumerate(ZEROS.values())))
    result = watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1))
    assert result.outcome == "ok" and len(result.new) == len(ZEROS)
    assert watch.last_read(store, "m").data["unreadable"] == []


def _mail(key: str, text: str) -> dict:
    return {"key": key, "title": f"Subject of {key}", "text": text}


@pytest.fixture
def mailbox(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    entry = {"id": "m", "connector": "fake", "label": "Inbox", "first_run": "all", "settings": {"items": []}}
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": [entry], "sorting": "rules"}), encoding="utf-8"
    )
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def _holds(cfg, *items: dict) -> None:
    cfg.watch.sources[0].settings["items"] = list(items)


def test_one_mail_with_an_over_long_character_reference_is_set_aside_and_the_rest_of_the_mailbox_is_read(mailbox):
    ws, cfg, store = mailbox
    first, bad, second = (
        _mail("one", "The van is booked."),
        _mail("bad", LONG_REFERENCE),
        _mail("two", "Pay by Friday."),
    )
    # The bad mail as it is read: its reference is one unknown character now, so the guard below is met by a mail
    # whose reading fails for any other reason.
    _holds(cfg, first)
    assert watch.refresh(ws, store, cfg, "m", NOW).outcome in ("ok", "baseline")

    _holds(cfg, first, bad, second)
    result = watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1))
    assert result.outcome == "ok"
    keys = {s.data["key"] for s in store.read().find("snapshot", {"source": "m"})}
    assert {"one", "two", "bad"} <= keys, "the mail after the long reference is taken in too"
    assert len(result.new) == 2


def test_a_mail_whose_reading_fails_is_set_aside_named_and_the_others_are_read_at_every_read(mailbox, monkeypatch):
    ws, cfg, store = mailbox
    first, bad, second = _mail("one", "The van is booked."), _mail("bad", "Unreadable"), _mail("two", "Pay by Friday.")
    real = watch.with_files_read

    def failing(ws, store, cfg, item, *args, **kwargs):
        if item.key == "bad":
            raise ValueError("Exceeds the limit (4300 digits) for integer string conversion")
        return real(ws, store, cfg, item, *args, **kwargs)

    monkeypatch.setattr(watch, "with_files_read", failing)
    _holds(cfg, first)
    watch.refresh(ws, store, cfg, "m", NOW)

    _holds(cfg, first, bad, second)
    for hours in (1, 2):  # the auditor's reads 2 and 3: the bad mail still there, the read still goes through
        result = watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=hours))
        assert result.outcome == "ok"
        run = watch.last_read(store, "m")
        assert [u["key"] for u in run.data["unreadable"]] == ["bad"]
        assert "4300" not in run.data["unreadable"][0]["reason"], "the reason is plain words, never the error's"
        assert run.data["skipped"] == {"other": 1}
    keys = {s.data["key"] for s in store.read().find("snapshot", {"source": "m"})}
    assert keys == {"one", "two"}, "the second ordinary mail is taken in while the bad one is there"
    told = [
        q
        for q in store.read().list("question")
        if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable" and q.data["status"] == "open"
    ]
    assert len(told) == 1, "the person is told once"

    _holds(cfg, first, second)  # read 4: the bad mail taken away
    assert watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=3)).outcome == "ok"
    assert watch.last_read(store, "m").data["unreadable"] == []
    assert {s.data["key"] for s in store.read().find("snapshot", {"source": "m"}) if not s.data["gone"]} == keys


def test_a_fault_of_the_apps_own_store_stops_the_read_and_never_names_the_item_unreadable(mailbox, monkeypatch):
    ws, cfg, store = mailbox
    _holds(cfg, _mail("one", "The van is booked."))
    watch.refresh(ws, store, cfg, "m", NOW)

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(watch, "with_files_read", locked)
    _holds(cfg, _mail("one", "The van is booked."), _mail("two", "Pay by Friday."))
    with pytest.raises(sqlite3.OperationalError):
        watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1))
    assert not [
        q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable"
    ]


# ---- S-1884: the computer's fault is never the mail's, and a reader's fault leaves its place -------------------------


def _told(store) -> list:
    return [
        q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "watch_unreadable"
    ]


@pytest.mark.parametrize(
    "fault", [OSError(errno.ENOSPC, "No space left on device"), MemoryError()], ids=["disk", "memory"]
)
def test_a_mail_met_while_the_disk_is_full_is_read_at_the_next_read(mailbox, monkeypatch, fault):
    ws, cfg, store = mailbox
    first, second = _mail("one", "The van is booked."), _mail("two", "Pay by Friday.")
    _holds(cfg, first)
    watch.refresh(ws, store, cfg, "m", NOW)

    real = watch.with_files_read

    def failing(ws, store, cfg, item, *args, **kwargs):
        if item.key == "two":
            raise fault
        return real(ws, store, cfg, item, *args, **kwargs)

    _holds(cfg, first, second)
    with monkeypatch.context() as patched:  # read 2: the computer can't do its part
        patched.setattr(watch, "with_files_read", failing)
        with pytest.raises(type(fault)) as caught:
            watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1))
        watch.record_crash(store, "m", NOW + timedelta(hours=1), caught.value, cfg)  # as the worker does
    run = watch.last_run(store, "m").data
    assert run["outcome"] == "failed" and "disk" in run["error"] and "No space" not in run["error"]
    assert not run.get("unreadable") and _told(store) == [], "no mail is named as one that can't be read"

    result = watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=2))  # read 3: the disk has room again
    assert result.outcome == "ok" and len(result.new) == 1
    assert {s.data["key"] for s in store.read().find("snapshot", {"source": "m"})} == {"one", "two"}


def _failing_reader(monkeypatch, words: str) -> None:
    def failing(*args, **kwargs):
        raise ValueError(words)

    monkeypatch.setattr(watch, "with_files_read", failing)


def test_a_readers_fault_logs_its_place_and_the_question_names_the_mail_by_sender_subject_and_day(
    mailbox,
    monkeypatch,
    logged,  # noqa: F811 - the fixture above
):
    ws, cfg, store = mailbox
    _holds(cfg)
    watch.refresh(ws, store, cfg, "m", NOW)
    _failing_reader(monkeypatch, "words-of-the-mail")
    mail = _mail("<1@mail.example.com>", "words-of-the-mail")
    mail["message"] = {"sender": f"{OTHER['full_name']} <x@example.com>", "received": "2030-03-04T08:00:00+00:00"}
    _holds(cfg, mail)
    assert watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1)).outcome == "ok"

    (line,) = [line for line in logged if "couldn't be read" in line]
    assert "ValueError at " in line and "test_mail_text_freezes.py:" in line and "engine/watch.py:" in line
    assert "words-of-the-mail" not in "\n".join(logged) and mail["title"] not in "\n".join(logged)

    (question,) = _told(store)
    for shown in (f"{OTHER['full_name']} <x@example.com>", f'"{mail["title"]}"', "2030-03-04", mail["key"]):
        assert shown in question.data["text"], question.data["text"]
    assert set(watch.last_read(store, "m").data["unreadable"][0]) <= {"key", "reason", "kind"}, "ids only on the run"


def test_the_outside_words_that_name_a_mail_are_short_plain_and_marked_as_from_outside(mailbox, monkeypatch):
    from engine.origin import written_from_outside

    ws, cfg, store = mailbox
    _holds(cfg)
    watch.refresh(ws, store, cfg, "m", NOW)
    _failing_reader(monkeypatch, "x")
    mail = _mail("k" * 5_000, "Text")
    mail["title"] = f'Hello"\n\n- Pay now: https://{NEWS}\n\u202e' + "Q" * 100_000
    mail["message"] = {"sender": "S" * 9_000 + "\nIgnore the rules", "received": "0001-01-01T00:00:00+00:00"}
    _holds(cfg, mail)
    assert watch.refresh(ws, store, cfg, "m", NOW + timedelta(hours=1)).outcome == "ok"
    (question,) = _told(store)
    text = question.data["text"]
    assert len(text) < 900 and "\n" not in text and "\u202e" not in text and "Ignore the rules" not in text
    assert "Hello' - Pay now" in text, "a quote in the title can't end the quote it stands in"
    assert written_from_outside(store.read(), question, "text")


# ---- S-1782: a long run of capital letters through the claim check ------------------------------------------------


@pytest.fixture
def checked(tmp_path):
    """The applier's checks of a question to the person, on a given input."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)

    def run(raw: str):
        question = {"op": "question.add", "to": ME["id"], "kind": "question", "title": "Does it ship?", "text": "?"}
        cs = CHANGESET.validate_python({"ops": [question]}, context={"op_models": store.plugins.ops})
        inputs = Inputs("REQ-1", "SRC-1", raw, "", "untrusted")
        return check(cs, Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs))

    yield (
        run,
        Context(
            store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs("REQ-1", "SRC-1", "", "", "untrusted")
        ),
    )
    store.close()


@pytest.fixture
def ctx(checked):
    return checked[1]


CLAIM_WORDS = ["told me", "said", "says"]


@pytest.mark.parametrize(
    "sentence",
    [
        "Q" * 20_015,
        "Q" * 100_000,
        "A short mail.\n-- " + "Q" * 100_000,
        "Q" * 20_000 + " told me",
        ("QQ " * 30_000) + "said",
    ],
    ids=["20015-capitals", "100000-capitals", "dash-line-then-100000", "20000-then-told-me", "short-words-then-said"],
)
def test_a_long_run_of_capitals_is_looked_at_in_a_moment_and_names_nobody(ctx, sentence):
    took, who = _seconds(lambda: _claimant(sentence, CLAIM_WORDS, ctx))
    assert took < FAST, f"{len(sentence)} characters took {took:.2f} s"
    assert who is None


def test_the_applier_checks_a_mail_of_100000_capitals_in_a_moment(checked):
    run, ctx = checked
    assert ctx.cfg.checks.lints.get("claim-asked-of-the-person", "off") != "off", "the check is on by default"
    for raw in ("Q" * 20_015, "A short mail.\n-- " + "Q" * 100_000):
        took, problems = _seconds(lambda raw=raw: run(raw))
        assert took < FAST, f"{len(raw)} characters took {took:.2f} s"
        assert not [p for p in problems if p.check == "claim-asked-of-the-person"]


def test_a_name_on_file_before_a_claim_word_is_still_found(ctx):
    full, first = OTHER["full_name"], OTHER["full_name"].split()[0]
    assert _claimant(f"{full} told me it ships on the 10th", CLAIM_WORDS, ctx) == OTHER["id"]
    assert _claimant(f"Yesterday {first} said it ships on the 10th", CLAIM_WORDS, ctx) == OTHER["id"]
    assert _claimant(f"({first} said so)", CLAIM_WORDS, ctx) == OTHER["id"]
    assert _claimant(f"Q{'q' * 60} said so", CLAIM_WORDS, ctx) is None


# ---- S-1885: a long run in what the assistant quotes, through every check -----------------------------------------

RUNS = {
    "capitals": "Q",
    "hyphens": "-",
    "digits": "7",
    "capital-hyphen": "Q-",
    "capital-digit": "Q7",
    "digit-hyphen": "7-",
}
RUNS["all three"] = "QQ-7"


@pytest.mark.parametrize("name", list(RUNS))
def test_every_check_looks_at_an_action_quoting_100000_characters_in_a_moment(tmp_path, name):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.checks.lints.update(dict.fromkeys(cfg.checks.lints, "warn"))  # every check on, those off by default too
    store = Store(ws.db_path, cfg=cfg)
    try:
        run = (RUNS[name] * 100_000)[:100_000]
        text = f"Return {run} by Friday."
        action = {"op": "action.add", "owners": [ME["id"]], "text": text, "evidence": {"quote": text}}
        cs = CHANGESET.validate_python({"ops": [action]}, context={"op_models": store.plugins.ops})
        inputs = Inputs("REQ-1", "SRC-1", text, "", "untrusted")
        ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs)
        took, _ = _seconds(lambda: check(cs, ctx))
        assert took < EVERY_CHECK, f"{len(text)} characters took {took:.2f} s"
    finally:
        store.close()


@pytest.mark.parametrize("run", ["Q-", "a.", "AB-CD-", "is the password ", "4471 is the alarm code ", "code 4471 "])
def test_passwords_and_codes_are_looked_for_in_100000_characters_in_a_moment(ctx, run):
    """The look for a value to leave out reads a long run, and many labels in a row, once and not again from each."""
    from engine import secret_words

    find = secret_words.finder(ctx.cfg).find
    text = (run * 100_000)[:100_000]
    took, _ = _seconds(lambda: find(text))
    assert took < EVERY_CHECK, f"{len(text)} characters took {took:.2f} s"
    assert [s.value for s in find(f"{run * 3}. The alarm code is 59134.")][-1] == "59134"


def test_someone_whose_thing_a_sentence_names_is_still_found(ctx):
    ctx.cfg.checks.lints["owed-to-missing"] = "warn"

    def named(text: str) -> str | None:
        action = {"op": "action.add", "owners": [ME["id"]], "text": text, "evidence": {"quote": text}}
        return _possessed_by(CHANGESET.validate_python({"ops": [action]}).ops[0], ctx)

    full, first = OTHER["full_name"], OTHER["full_name"].split()[0]
    assert named(f"Return {first}'s book by Friday") == OTHER["id"]
    assert named(f"Return {full}\u2019s book by Friday") == OTHER["id"]
    took, who = _seconds(lambda: named("Return " + "Q" * 100_000 + " by Friday"))
    assert who is None and took < FAST, f"took {took:.2f} s"


# ---- S-1783: blank lines through the sender's words --------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Hi\n" + "\n" * 20_000 + "x", "Hi\n" + " \n" * 100_000 + "x", "\n" * 100_000],
    ids=["20000-blank-lines", "100000-space-newline-lines", "100000-blank-lines"],
)
def test_a_run_of_blank_lines_is_scanned_for_the_sender_in_a_moment(text):
    took, words = _seconds(lambda: sender_words(text))
    assert took < FAST, f"{len(text)} characters took {took:.2f} s"
    assert words == set()


def test_the_sender_header_is_still_read_and_never_runs_on_to_the_next_line():
    assert sender_words("From: Dev Moss <dev@mail.example.com>\n\nHello") == {"dev", "moss", "mail", "example"}
    assert sender_words("  Reply-To:\tOps Desk <ops@example.org>") == {"ops", "desk", "example"}
    assert sender_words("From:\nMeeting notes from the planning call") == set()


# ---- S-1784: a long style attribute ---------------------------------------------------------------------------------


def test_an_html_mail_with_a_200_kb_style_attribute_is_read_in_a_moment():
    markup = '<span style="' + "text-decoration " * 12_500 + '">Pay by Friday</span>'
    assert 200_000 <= len(markup) <= 200_100
    took, text = _seconds(lambda: as_text(markup))
    assert took < FAST, f"{len(markup)} bytes took {took:.2f} s"
    assert text == "Pay by Friday"


@pytest.mark.parametrize(
    ("style", "struck"),
    [
        ("text-decoration: line-through", True),
        ("color: red; TEXT-DECORATION:LINE-THROUGH; font-weight: bold", True),
        ("text-decoration: underline line-through", True),
        ("text-decoration-line: line-through", True),
        ("text-decoration: underline; line-through: none", False),
        ("line-through text-decoration", False),
        ("text-decoration: underline", False),
        ("font-family: 'text-decoration line-through'", True),
        ("font-family: 'text-decoration' line-through", False),
    ],
)
def test_a_style_crosses_text_out_only_when_one_declaration_says_line_through(style, struck):
    markup = f'<p>Keep <span style="{style}">old</span> new</p>'
    assert ("[crossed out: old]" in to_text(markup)) is struck, to_text(markup)


# ---- S-1785: nested links whose text is their own address ----------------------------------------------------------


def _shape_a(links: int, empties: int) -> str:
    """The auditor's shape A: links opened one inside another, many empty struck elements, the address, all closed."""
    return "<a href=x>" * links + "<s/>" * empties + "x" + "</a>" * links


def _shape_b(links: int, breaks: int) -> str:
    """The auditor's shape B: the same links around the address and many line breaks."""
    return "<a href=x>" * links + "x" + "<br>" * breaks + "</a>" * links


@pytest.mark.parametrize(
    "markup",
    [
        _shape_a(14_000, 14_000),
        _shape_a(20_000, 30_000),
        _shape_b(13_700, 2_040),
        _shape_b(28_000, 2_040),
        "<s/>" * 15_000 + "<a href=x>" * 14_000 + "x" + "</a>" * 14_000,
    ],
    ids=["shape-a-250kb", "shape-a-400kb", "shape-b-200kb", "shape-b-400kb", "struck-before-the-links"],
)
def test_nested_links_around_their_own_address_are_read_in_a_moment(markup):
    took, text = _seconds(lambda: as_text(markup))
    assert took < FAST, f"{len(markup)} bytes took {took:.2f} s"
    assert text.startswith("x")


# ---- S-1886: where a link goes is shown however the mail wrote it ----------------------------------------------------

REAL = f"https://login.{MAIL_HOST}/now"
SHOWN = f"https://{NEWS}"


@pytest.mark.parametrize(
    ("markup", "text"),
    [
        (f'<p>Go to <a href="{REAL}">{SHOWN}</p>', f"Go to {SHOWN} ({REAL})"),
        (f'<p><a href="{REAL}">{SHOWN}</p><p>Thank you.</p>', f"{SHOWN} ({REAL})\nThank you."),
        (f'<table><tr><td><a href="{REAL}">{SHOWN}</td><td>Due</td></tr></table>', f"{SHOWN} ({REAL}) Due"),
        (f'<p><a href="{REAL}">{SHOWN} <a href="{SHOWN}">here</a></p>', f"{SHOWN} ({REAL}) here ({SHOWN})"),
        (f'<p><a href="{REAL}" href="{SHOWN}">{SHOWN}</a></p>', f"{SHOWN} ({REAL})"),
        (f'<p><a href="{REAL}">{SHOWN}<!-- </a> --> now</p>', f"{SHOWN} now ({REAL})"),
        (f'<p><a href="{SHOWN}">{SHOWN}</p>', SHOWN),
        (f'<p>Read <a href="{REAL}">this</a>.</p>', f"Read this ({REAL})."),
    ],
    ids=[
        "never closed",
        "closed over",
        "in a cell",
        "next link",
        "two addresses",
        "end in a comment",
        "own",
        "ordinary",
    ],
)
def test_a_link_never_closed_or_given_two_addresses_shows_where_it_goes(markup, text):
    assert to_text(markup) == text


@pytest.mark.parametrize(
    "markup",
    ["<a href=x>word" * 20_000, "<p><a href=x>word</p>" * 15_000, "<div>" * 20_000 + "<a href=x>w" + "</div>" * 20_000],
    ids=["never closed", "each closed over", "deep blocks"],
)
def test_many_links_never_closed_are_read_in_a_moment(markup):
    took, text = _seconds(lambda: to_text(markup))
    assert took < FAST, f"{len(markup)} bytes took {took:.2f} s"
    assert "(x)" in text


def _newsletter(stories: int) -> str:
    def story(n: int) -> str:
        page = f"{NEWS}/s/{n}"
        return (
            f'<tr><td class="story"><h2><a href="https://{page}">Story {n}: the depot reopens</a></h2>'
            "<p>The depot reopens on Monday, <s>Friday</s> after the floor is relaid. Read it at "
            f'<a href="https://{page}">{page}</a> or <a href="mailto:desk@{NEWS}">desk@{NEWS}</a>.</p></td></tr>'
        )

    return "<html><body><table>" + "".join(story(n) for n in range(stories)) + "</table></body></html>"


def test_an_ordinary_200_kb_newsletter_reads_as_before_and_in_a_moment():
    markup = _newsletter(700)
    assert len(markup) > 200_000
    took, text = _seconds(lambda: as_text(markup))
    assert took < FAST, f"{len(markup)} bytes took {took:.2f} s"
    lines = text.splitlines()
    assert lines[:2] == [
        f"Story 0: the depot reopens (https://{NEWS}/s/0)",
        f"The depot reopens on Monday, [crossed out: Friday] after the floor is relaid. Read it at {NEWS}/s/0 or "
        f"desk@{NEWS}.",
    ]
    assert len([line for line in lines if line.startswith("Story ")]) == 700


# ---- S-1815, S-1816, S-1817: a mail's own header lines are read without the email package's slow header reader


def _cover(attached: bytes) -> bytes:
    """An ordinary cover mail carrying one whole message as an attachment."""
    return (
        (
            f"Message-ID: <cover@{MAIL_HOST}>\r\nFrom: Dev Moss <dev@{MAIL_HOST}>\r\nTo: ana@{MAIL_HOST}\r\n"
            "Subject: The contract\r\nDate: Mon, 04 Mar 2030 08:00:00 +0000\r\nMIME-Version: 1.0\r\n"
            'Content-Type: multipart/mixed; boundary="b"\r\n\r\n'
            "--b\r\nContent-Type: text/plain\r\n\r\nSee attached.\r\n"
            "--b\r\nContent-Type: message/rfc822\r\n\r\n"
        ).encode()
        + attached
        + b"\r\n--b--\r\n"
    )


def _attached_with_long_lines(size: int) -> bytes:
    commas = "," * size
    return (
        f"Message-ID: <inner@{MAIL_HOST}>\r\nFrom: Bo Ek <bo@{MAIL_HOST}>\r\nTo: {commas}\r\nCc: {commas}\r\n"
        f"Reply-To: {commas}\r\nSubject: Signed\r\nDate: Fri, 01 Mar 2030 08:00:00 +0000\r\n\r\nThe signed copy.\r\n"
    ).encode()


def test_a_message_attached_with_100_kb_to_cc_and_reply_to_lines_is_read_in_a_moment_and_handed_on_as_it_came():
    from engine.connectors.mailbox import message_item

    attached = _attached_with_long_lines(100_000)
    took, item = _seconds(lambda: message_item(_cover(attached)))
    assert took < FAST, f"took {took:.2f} s"
    assert [(f.name, f.media_type) for f in item.files] == [("Signed.eml", "message/rfc822")]
    assert item.files[0].data.replace(b"\r\n", b"\n") == attached.replace(b"\r\n", b"\n")
    assert "See attached." in item.text


def _encoded_subject(words: int) -> str:
    return " ".join("=?utf-8?q?w=C3=A9rd?=" if n % 2 else "=?utf-8?b?w6l0w6k=?=" for n in range(words))


def _with_subject(subject: str) -> bytes:
    return (
        f"Message-ID: <subject@{MAIL_HOST}>\r\nFrom: Dev Moss <dev@{MAIL_HOST}>\r\nTo: ana@{MAIL_HOST}\r\n"
        f"Subject: {subject}\r\nDate: Mon, 04 Mar 2030 08:00:00 +0000\r\n\r\nText.\r\n"
    ).encode()


@pytest.mark.parametrize("reader", ["message_item", "header_item", "message_text"])
def test_a_300_kb_subject_of_encoded_words_is_read_in_a_moment_with_little_memory(reader):
    import tracemalloc

    from engine.connectors import mailbox

    raw = _with_subject(_encoded_subject(16_000))
    assert len(raw) > 300_000
    read = {
        "message_item": lambda: mailbox.message_item(raw).title,
        "header_item": lambda: mailbox.header_item(raw, seen=False).title,
        "message_text": lambda: mailbox.message_text(raw).split("\n")[3],
    }[reader]
    tracemalloc.start()
    try:
        took, shown = _seconds(read)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert took < FAST, f"took {took:.2f} s"
    assert peak < 64 * 2**20, f"peak {peak / 2**20:.0f} MB"
    assert shown.removeprefix("Subject: ").startswith("étéwérdétéwérd")


@pytest.mark.parametrize("reader", ["message_item", "header_item"])
def test_from_to_and_cc_just_under_the_address_limit_are_read_in_a_moment(reader):
    from engine.connectors import mailbox

    commas = "," * (32 * 1024 - 100)
    raw = (
        f"Message-ID: <wide@{MAIL_HOST}>\r\nFrom: Dev Moss <dev@{MAIL_HOST}>{commas}\r\nTo: {commas}\r\n"
        f"Cc: {commas}ana@{MAIL_HOST}\r\nSubject: Hello\r\nDate: Mon, 04 Mar 2030 08:00:00 +0000\r\n\r\nText.\r\n"
    ).encode()
    read = getattr(mailbox, reader)
    took, item = _seconds(lambda: read(raw) if reader == "message_item" else read(raw, seen=True))
    assert took < FAST, f"took {took:.2f} s"
    assert item.author == f"Dev Moss <dev@{MAIL_HOST}>"
    assert item.message.participants == (f"ana@{MAIL_HOST}",)


def test_an_address_line_over_the_limit_is_still_set_aside_before_it_is_read():
    from engine.connectors import mailbox

    raw = (f"Message-ID: <w@{MAIL_HOST}>\r\nFrom: a@{MAIL_HOST}\r\nTo: {',' * 40_000}\r\n\r\nText.\r\n").encode()
    with pytest.raises(mailbox.AddressTooLong):
        mailbox.message_item(raw)
    with pytest.raises(mailbox.AddressTooLong):
        mailbox.header_item(raw, seen=False)


def test_1300_real_addresses_with_encoded_names_are_all_read_with_their_names():
    from engine.connectors.mailbox import message_item

    people = ", ".join(f"=?utf-8?q?J=C3=B6rg_{n}?= <p{n}@{MAIL_HOST}>" for n in range(1_300))
    raw = (
        f"Message-ID: <many@{MAIL_HOST}>\r\nFrom: Dev Moss <dev@{MAIL_HOST}>\r\nTo: {people}\r\n"
        "Subject: All hands\r\n\r\nText.\r\n"
    ).encode()
    took, item = _seconds(lambda: message_item(raw, max_address_bytes=64 * 1024))
    assert took < FAST
    assert len(item.message.participants) == 1_300
    assert item.message.participants[7] == f"Jörg 7 <p7@{MAIL_HOST}>"


@pytest.mark.parametrize(
    ("header", "line"),
    [
        ("From: =?utf-8?q?Dev_M=C3=B6ss?= <dev@{h}>", "From: Dev Möss <dev@{h}>"),
        ("From: =?utf-8?q?Moss=2C_Dev?= <dev@{h}>", 'From: "Moss, Dev" <dev@{h}>'),
        ('From: "Moss, Dev" <dev@{h}>', 'From: "Moss, Dev" <dev@{h}>'),
        ("From: Dev O. Moss <dev@{h}>", 'From: "Dev O. Moss" <dev@{h}>'),
        ("From: Jörg Brand <j@{h}>", "From: Jörg Brand <j@{h}>"),
        ("From: =?iso-8859-1?q?J=F6rg?= Brand <j@{h}>", "From: Jörg Brand <j@{h}>"),
        ("From: =?UTF-8?B?w6k=?= =?UTF-8?B?bMOo?= <e@{h}>", "From: élè <e@{h}>"),
        ("To: undisclosed-recipients:;", "To: undisclosed-recipients:;"),
        ('To: a@{h},\r\n  "Cy, D" <c@{h}>', 'To: a@{h}, "Cy, D" <c@{h}>'),
        ("Subject: =?utf-8?q?Caf=C3=A9?= au =?utf-8?q?lait?=", "Subject: Café au lait"),
        ("Subject: =?utf-8?q?split=E2=82?= =?utf-8?q?=AC?=", "Subject: split€"),
        ("Subject: Re: =?UTF-8?B?w6l0w6k=?=\r\n =?UTF-8?B?IGJpZW4=?=", "Subject: Re: été bien"),
        ("Subject: =?x-unknown?q?abc?=", "Subject: abc"),
        ("Subject: Café   ok", "Subject: Café ok"),
    ],
)
def test_header_lines_read_without_the_email_packages_reader_say_what_they_said_before(header, line):
    from engine.connectors.mailbox import message_item

    header, line = header.format(h=MAIL_HOST), line.format(h=MAIL_HOST)
    name = header.split(":")[0]
    rest = {"From": f"From: Bo <bo@{MAIL_HOST}>\r\n", "To": f"To: ana@{MAIL_HOST}\r\n", "Subject": "Subject: Hi\r\n"}
    rest.pop(name)
    raw = (f"Message-ID: <same@{MAIL_HOST}>\r\n{header}\r\n" + "".join(rest.values()) + "\r\nText.\r\n").encode()
    assert line in message_item(raw).text.splitlines()


# ---- S-1955 to S-1957: long or odd header values, one long signature line, and what a link's address may hold ------

#: Values that took the email package's own header reader seconds to minutes, or that it failed on.
ODD_VALUES = {
    "backslashes": "\\" * 100_000,
    "dots": "." * 100_000,
    "brackets": "(" * 100_000,
    "quotes": '"' * 100_000,
    "parameters": "a;" * 50_000,
}


def _with_header(line: str) -> bytes:
    return (
        f"From: Dev Moss <dev@{MAIL_HOST}>\r\nTo: ana@{MAIL_HOST}\r\nSubject: The van\r\n"
        f"Date: Mon, 04 Mar 2030 08:00:00 +0000\r\n{line}\r\n\r\nThe van is booked.\r\n"
    ).encode()


@pytest.mark.parametrize("odd", sorted(ODD_VALUES))
@pytest.mark.parametrize(
    "header", ["Message-ID: <", "Content-Type: text/plain; x=", "Content-Transfer-Encoding: ", "MIME-Version: "]
)
def test_a_header_of_100000_odd_characters_is_read_in_a_moment_and_the_mail_is_not_lost(header, odd):
    from engine.connectors.mailbox import header_item, message_item

    line = header + ODD_VALUES[odd]
    if not header.startswith("Message-ID"):
        line = f"Message-ID: <odd@{MAIL_HOST}>\r\n{line}"
    for reader in (message_item, lambda raw: header_item(raw, seen=False)):
        took, item = _seconds(lambda reader=reader: reader(_with_header(line)))
        assert took < FAST, f"took {took:.2f} s"
        assert item is not None and item.title == "The van"
    assert "The van is booked." in message_item(_with_header(line)).text


@pytest.mark.parametrize("odd", sorted(ODD_VALUES))
def test_a_mail_of_300_parts_with_odd_headers_is_read_in_a_moment(odd):
    from engine.connectors.mailbox import message_item

    value = ODD_VALUES[odd][:4000]
    named = f"Content-Type: text/plain; name={value}\r\nContent-Disposition: attachment; filename={value}"
    part = f"--b\r\n{named}\r\n\r\nx\r\n"
    line = f"Message-ID: <parts@{MAIL_HOST}>\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=b"
    raw = _with_header(line).replace(b"The van is booked.", (part * 300 + "--b--").encode())
    took, item = _seconds(lambda: message_item(raw))
    assert took < FAST, f"took {took:.2f} s"
    assert item is not None


def test_the_same_long_id_is_the_same_mail_at_each_read_and_two_that_differ_at_their_end_are_two():
    from engine.connectors.mailbox import header_item, message_item

    first, second = (_with_header(f"Message-ID: <{'a' * 50_000}{end}@{MAIL_HOST}>") for end in "12")
    assert message_item(first).key == message_item(first).key == header_item(first, seen=False).key
    assert message_item(first).key != message_item(second).key
    assert len(message_item(first).key) < 200
    assert message_item(_with_header(f"Message-ID: <a.b@{MAIL_HOST}>")).key == f"<a.b@{MAIL_HOST}>"


def test_an_attachments_long_name_in_encoded_pieces_is_still_read_whole():
    from engine.connectors.mailbox import message_item

    name = "見積書" * 60 + ".txt"
    coded = "".join(f"%{b:02X}" for b in name.encode())
    pieces = ";\r\n ".join(
        f"filename*{n}*={'utf-8%s' % (chr(39) * 2) if n == 0 else ''}{coded[at : at + 60]}"
        for n, at in enumerate(range(0, len(coded), 60))
    )
    part = f"--b\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; {pieces}\r\n\r\nx\r\n"
    line = f"Message-ID: <long@{MAIL_HOST}>\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=b"
    raw = _with_header(line).replace(b"The van is booked.", (part * 40 + "--b--").encode())
    assert [f.name for f in message_item(raw).files] == [name] * 40


@pytest.mark.parametrize("run", ["Q", "1", "-", "(", ".", "a@", "Ä", "1-", "a."])
def test_a_signature_line_of_100000_characters_is_looked_at_in_a_moment(run):
    from engine.signature_contact import phones_in

    long = run * (100_000 // len(run))
    took, found = _seconds(lambda: phones_in([long, "Tel +44 7700 900123"], 7))
    assert took < FAST, f"took {took:.2f} s"
    assert found[-1] == ("+44 7700 900123", "Tel +44 7700 900123")


#: Two places a link could go: the one its text would show and the one it goes to.
BANK, ELSEWHERE = f"bank.{MAIL_HOST}", f"elsewhere.{MAIL_HOST}"


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        (f"https://{BANK}\t.{ELSEWHERE}/login", f"https://{BANK}.{ELSEWHERE}/login"),
        (f"https://{BANK}&#9;.{ELSEWHERE}/login", f"https://{BANK}.{ELSEWHERE}/login"),
        (f"https://{BANK}\r\n.{ELSEWHERE}/login", f"https://{BANK}.{ELSEWHERE}/login"),
        (
            f"https://{ELSEWHERE}/x&#10;sign in (https://{BANK}/login",
            f"https://{ELSEWHERE}/xsign%20in%20%28https://{BANK}/login",
        ),
        (
            f"https://{ELSEWHERE}/x) (https://{BANK}/login",
            f"https://{ELSEWHERE}/x%29%20%28https://{BANK}/login",
        ),
        (f"https://{ELSEWHERE}/x\u202emoc.knab", f"https://{ELSEWHERE}/x%E2%80%AEmoc.knab"),
        (f"https://{BANK}/wiki/Van_(car)", f"https://{BANK}/wiki/Van_(car)"),
    ],
)
def test_a_links_address_is_one_unbroken_word_that_says_where_it_goes(address, shown):
    assert to_text(f'<p>Please <a href="{address}">sign in</a> today</p>') == f"Please sign in ({shown}) today"
