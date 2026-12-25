"""A long mail is split and cleaned in time in line with its length (design 6.6, S-1694): a log, a long thread or a
mail of many short lines never holds up the reading of mail. The inputs are the audit's (re-check 5, item 3), and a
line of many spaces after "On" found beside them."""

from __future__ import annotations

import time

import pytest

from engine.cleaning import clean
from engine.config.schema import CleaningSettings
from engine.reply_split import split_message

SETTINGS = CleaningSettings()
#: Every input here was measured at a third of a second or less; the bound allows for a machine several times slower.
#: A read whose time grows with the square of the length takes far longer than it.
FAST = 2.0

LONG = {
    "sentences-4000-lines": "We will ship the order on Friday, please confirm the address.\n" * 4_000,
    "ok-8000-lines": "ok\n" * 8_000,
    "from-lines-200kb": "From: x\n" * 25_000,
    "name-colon-lines-200kb": "Sam: ok\n" * 25_000,
    "delimiter-lines-200kb": "-- \n" * 50_000,
    "blank-lines": "hi\n" + "\n" * 20_000 + "end\n",
    "on-then-spaces": "On " + " " * 20_000 + "x\n> q\n",
    "schrieb-many-times": "x " + "schrieb " * 5_000 + "\n> q\n",
    "notice-lines": "This email is confidential\n" * 8_000,
}


@pytest.mark.parametrize("name", sorted(LONG))
def test_a_long_mail_is_split_in_time_in_line_with_its_length(name):
    text = LONG[name]
    start = time.thread_time()
    parts = split_message(text)
    assert time.thread_time() - start < FAST
    assert len(parts.new) + len(parts.quoted) + len(parts.signature) == len(text)


@pytest.mark.parametrize("name", sorted(LONG))
def test_a_long_mail_is_cleaned_in_time_in_line_with_its_length(name):
    start = time.thread_time()
    clean(LONG[name], SETTINGS)
    assert time.thread_time() - start < FAST


def test_a_long_mail_still_loses_only_its_signature():
    body = "Line of the report.\n" * 5_000
    parts = split_message(body + "Thanks,\nDev Moss\n")
    assert parts.new == body and parts.signature == "Thanks,\nDev Moss\n"
    header = "From: dev.moss@example.com\n\n"
    out = clean(header + body + "Sent from my phone\nDev Moss\n\nMore after the signature.\n", SETTINGS).text
    assert "Dev Moss" not in out and out.endswith("More after the signature.")
    assert out.count("Line of the report.") == 5_000
