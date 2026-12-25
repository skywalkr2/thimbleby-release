"""Hostile text never freezes the scan (design 6.22): a message of long runs of spaces, an indented next line, very
long lines, runs of commas or of capitals, or a tag with a long run of spaces and "=" is read in well under a second by
the markup check, the address finder, the term scan and the people finder; past those, the text a scan reads is capped
and the term scan has a time budget (S-1524, S-1693)."""

from __future__ import annotations

import re
import time

import pytest

from engine import addresses, html_text, names, new_terms
from engine.config.schema import LanguageFile
from engine.language_words import language_words
from engine.scan_limits import Budget, scanned
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

LANGUAGE = LanguageFile()
PATTERNS = language_words(LANGUAGE, "new_term_patterns")
IGNORE = language_words(LANGUAGE, "new_term_ignore")
POSTAL = addresses.address_patterns(LANGUAGE)

HOSTILE = {
    "spaces-then-indent": "1 " + "Main" + " " * 240 + "x" * 40 + "\n" + " " * 8 + "Town",
    "twenty-thousand-spaces": "12 Elm" + " " * 20_000 + "\n  next",
    "tabs": "12 Elm" + "\t" * 5_000 + "Zed",
    "digits-and-spaces": "1 " + "a " * 3_000,
    "capitals": "Alpha " * 4_000 + ",",
    "one-long-line": "9 " + "x" * 50_000,
    "many-lines": ("12 " + " " * 300 + "a\n") * 500,
    "commas": "1 " * 40 + "\n" + "," * 1990,
    "comma-space": ("Qty " + " ".join(str(n) for n in range(1, 21)) + "\n" + ", " * 140 + "\n") * 20,
    "digit-run": ("1 " * 1000 + "\n") * 10,
    "commas-then-digits": ("," * 1920 + "1 " * 40 + "\n") * 10,
    "capital-lines": ("A" * 2000 + "\n") * 20,
    "dotted-capitals": ("A." * 1000 + "\n") * 20,
    "hyphened-words": ("a-" * 1000 + "\n") * 20,
}
#: The auditor's bound for one input of these (re-check 5); the tests allow more for a loaded machine.
FAST = 0.5


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_address_finder_is_fast_on_hostile_text(name):
    text = HOSTILE[name]
    start = time.perf_counter()
    addresses.spans(text, POSTAL)
    addresses.blank(text, POSTAL)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_term_scan_is_fast_on_hostile_text(name):
    start = time.perf_counter()
    new_terms.candidates(HOSTILE[name], PATTERNS, IGNORE, POSTAL)
    assert time.perf_counter() - start < 1.0


def test_term_scan_reads_the_message_from_the_report():
    """A 300-character message with 240 spaces and an indented next line (the reported case)."""
    text = "5 " + "Oak" + " " * 240 + "Q" * 40 + "\n    Springfield"
    assert len(text) < 320
    start = time.perf_counter()
    new_terms.candidates(text, PATTERNS, IGNORE, POSTAL)
    assert time.perf_counter() - start < 1.0


def test_shipped_pattern_lists_survive_hostile_input():
    for patterns in (PATTERNS, POSTAL):
        for text in HOSTILE.values():
            for pattern in patterns:
                start = time.perf_counter()
                list(re.finditer(pattern, addresses.squeeze(text)[0] if patterns is POSTAL else text[:2000]))
                assert time.perf_counter() - start < 1.0, pattern


def test_a_real_address_is_still_found_across_a_squeezed_run():
    text = "Send to 12 Main Street,   Springfield,  IL   62704  USA today"
    found = addresses.spans(text, POSTAL)
    assert found
    start, end = found[0]
    assert text[start:end].startswith("12 Main")
    assert text[start:end].rstrip().endswith("USA")
    assert addresses.blank(text, POSTAL)[:start] == text[:start]
    assert len(addresses.blank(text, POSTAL)) == len(text)


#: The markup check as it was shipped before S-1693, kept only to compare answers on short samples.
_TAG_BEFORE = re.compile(rf"</?(?:{html_text._NAMES})(?:\s+[^<>]*=[^<>]*)?\s*/?>|<!doctype\s+html|<!--", re.IGNORECASE)
TAG_SAMPLES = [
    "<p>Hello</p>",
    'Hi,\n<a href="' + "https" + '://example.com">site</a>',
    '<td style="color: red" width=3>x</td>',
    "<br/>",
    "<br />",
    "<img src=x alt='a = b'>",
    "<a   href = 'x' >",
    "a < b and c > d",
    "<b and c>",
    "<abbr title=x>",
    "<p class>",
    "<p\n  class=x\n>",
    "<!DOCTYPE html><html>",
    "x <!-- note --> y",
    "<a href=x <b>",
    "<span>=</span>",
    "<table border=0 cellpadding=0><tr><td>1</td></tr></table>",
    "plain text with = signs and <angles",
]


@pytest.mark.parametrize("n", [400, 800])
def test_the_markup_check_reads_the_auditors_tag_fast(n):
    """Re-check 5, item 1: "Hello," then a tag with n spaces, n "=" and n letters (n=400 took 4.6 s, n=800 35.6 s)."""
    text = "Hello,\n<a" + " " * n + "=" * n + "a" * n
    start = time.perf_counter()
    assert html_text.looks_like_html(text) is False
    assert html_text.as_text(text) == text
    assert time.perf_counter() - start < FAST


def test_the_markup_check_reads_long_runs_inside_a_tag_fast():
    for text in ("<a" + " " * 20_000 + "b" * 20_000, "<p" + "\n" * 300, "<a " + "x=" * 20_000):
        start = time.perf_counter()
        html_text.looks_like_html(text)
        html_text.as_text(text)
        assert time.perf_counter() - start < FAST, text[:10]


def test_the_markup_check_finds_the_same_tags_as_before():
    for sample in TAG_SAMPLES:
        before, now = _TAG_BEFORE.search(sample), html_text._TAG.search(sample)
        assert (before and before.start()) == (now and now.start()), sample


@pytest.mark.parametrize(
    "text",
    [
        "1 " * 40 + "\n" + "," * 1990,
        ("," * 1920 + "1 " * 40 + "\n") * 10,
        ("Qty " + " ".join(str(n) for n in range(1, 21)) + "\n" + ", " * 140 + "\n") * 20,
        ("," * 1920 + "1 " * 40 + "\n") * 50,
    ],
    ids=["one-line-of-commas", "ten-lines-20kb", "price-list-6kb", "commas-100kb"],
)
def test_the_term_scan_reads_the_auditors_comma_messages_fast(text):
    """Re-check 5, item 2: runs of commas after a line of numbers (2 KB 0.98 s, 20 KB 8.21 s, 100 KB 44.75 s)."""
    start = time.perf_counter()
    new_terms.candidates(text, PATTERNS, IGNORE, POSTAL)
    assert time.perf_counter() - start < FAST


def test_the_address_patterns_still_find_real_addresses():
    for text, street in [
        ("Send to 12 Main Street, Springfield, IL 62704", "12 Main"),
        ("Ship to 400 Harbor Road\nPort Alder, PA 19000 USA", "400 Harbor"),
        ("Visit 7 Elm St ,  Fairhaven ,  MO 65810", "7 Elm"),
        ("Office: Fairhaven, MO 65810", "Fairhaven"),
        ("Box at P.O. Box 77", "P.O. Box 77"),
    ]:
        found = addresses.spans(text, POSTAL)
        assert found and text[found[0][0] :].startswith(street), text


def test_ids_and_header_lists_are_read_fast():
    """Re-check 5, item 4: one word of 200,000 capitals (44.9 s) and a To line of 200,000 commas (22.8 s)."""
    capitals = "A" * 200_000
    start = time.perf_counter()
    assert names._ID_WORDS.findall(capitals) == []
    assert time.perf_counter() - start < FAST
    header = "To: " + "," * 200_000 + "\n\nbody"
    start = time.perf_counter()
    assert names.header_entries(header) == []
    assert time.perf_counter() - start < FAST
    person = fixture_records(DEMO_B, "person")[0]
    people = names.People.from_records({person["id"]: person}, None)
    start = time.perf_counter()
    assert people.mentioned_in("From: a@example.com\n\n" + "B" * 50_000 + f" and {person['id']}") == {person["id"]}
    assert time.perf_counter() - start < FAST


def test_a_name_holding_a_long_run_before_an_at_sign_is_resolved_fast():
    """The pattern sweep on 33f5e3781: the address pattern in `engine/names.py` grows with the square of a run of
    letters (20 KB 1.3 s); a name to resolve can come from a header."""
    person = fixture_records(DEMO_B, "person")[0]
    people = names.People.from_records({person["id"]: person}, None)
    for text in ("a" * 200_000 + "@x", "a" * 100_000 + "@x " + "b@example.com", ("1." * 100_000) + "@"):
        start = time.perf_counter()
        people.resolve(text)
        assert time.perf_counter() - start < FAST, text[-20:]


def test_the_addresses_in_a_name_are_found_as_before():
    for text in [
        "Ada Lee <ada@example.com>",
        "a@b.c+d@e.f and x.y@z.example.com.",
        "a@b.c.@d.e a@@b.c @b.c a@b a@b. a.@b-c.d-e",
        "<odd,address@example.com>, c@example.com",
        "no address here",
        "",
    ]:
        assert names._addresses(text) == [m.span() for m in names._ADDRESS.finditer(text)], text
        assert names._without_addresses(text) == names._ADDRESS.sub(" ", text), text


def test_long_blank_stretches_in_a_page_are_read_fast_and_as_before():
    """The pattern sweep on 33f5e3781: the blank-around-boundaries pattern in `engine/html_text.py` grows with the
    square of a stretch of blanks with no boundary after it."""
    page = "<p>a</p>" + " " * 200_000 + "<p>b</p>" + "\t" * 200_000 + "c"
    start = time.perf_counter()
    html_text.to_text(page)
    assert time.perf_counter() - start < FAST
    before = re.compile(r"(?:[ \t\xa0]*\x00)+")
    for text in ["a \x00 \x00b", " \x00", "\x00\xa0\x00 ", "  a\t\x00", "\x00", "a  b", ""]:
        assert html_text._BOUNDARIES.sub("\n", text) == before.sub("\n", text), repr(text)


def test_ids_and_header_lists_read_the_same_as_before():
    line = "See PER-3, xPER-4 and AB-1CD-2, not ab-3 or -5; QQ-12-9 too"
    assert names._ID_WORDS.findall(line) == re.findall(r"[A-Z]+-\d+", line)
    quoted = ['"lee, ada" <ada@example.com>', "bo <bo@example.com>"]
    assert names.header_entries(f"To: {', '.join(quoted)}\n\nbody") == quoted  # a comma in quotes parts nobody
    for value in [
        "a@example.com,b@example.com",
        "<odd,address@example.com>, c@example.com",
        "x > y, z",
        "",
    ]:
        assert names.header_entries(f"To: {value}\n\nbody") == [
            w for w in dict.fromkeys(" ".join(p.split()) for p in re.split(r",(?![^<]*>)", value)) if w
        ]


def test_a_very_long_text_is_read_at_its_start_and_its_end():
    text = "first line\n" + "middle line\n" * 50_000 + "last line"
    kept = scanned(text, 10_000)
    assert len(kept) <= 10_000
    assert kept.startswith("first line\n") and kept.endswith("\nlast line")
    assert all(line in ("first line", "middle line", "last line") for line in kept.split("\n"))
    assert scanned("short", 10_000) == "short"


def test_the_term_scan_stops_cleanly_at_its_time_budget():
    """A scan whose budget runs out keeps what it found by then and raises nothing."""
    ticks = iter([0.0, 0.0, 0.0, 0.0, 9.0, 9.0, 9.0, 9.0])
    budget = Budget(1.0, clock=lambda: next(ticks))
    text = "QXA here\nQXB here\nQXC here\nQXD here"
    assert [word for word, _ in new_terms.candidates(text, PATTERNS, IGNORE, POSTAL, budget=budget)] == [
        "QXA",
        "QXB",
        "QXC",
    ]
    assert [word for word, _ in new_terms.candidates(text, PATTERNS, IGNORE, POSTAL)] == ["QXA", "QXB", "QXC", "QXD"]


def test_the_scans_read_only_as_much_of_an_input_as_the_setting_says(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.dispatch.scan_max_chars = 10_000
    store = Store(ws.db_path, cfg=cfg)
    try:
        text = "Ask the QXA desk.\n" + "nothing here\n" * 2_000 + "And the QXM desk.\n" + "nothing here\n" * 2_000
        text += "Then the QXZ desk."
        assert [word for word, _ in new_terms.unknown_words(store, cfg, text)] == ["QXA", "QXZ"]
        assert names.People(store, cfg).scan_chars == 10_000
    finally:
        store.close()
