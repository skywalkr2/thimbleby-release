"""Which part of a watched item past the largest input is read (design 6.6, S-1924): the newest message wherever it
stands in a thread, the start and the end of a text with no such structure, its attached files by name, and the person
told which part was missed. Everything here is made up."""

from __future__ import annotations

import time

import pytest

from engine import handled
from engine.long_input import part_of
from tests.test_long_inputs import _run, _watched_request, env  # noqa: F401  (env is a fixture)

HEAD = "From: Tilda Marlow <tilda@example.com>\nTo: me@example.com\nSubject: Season programme\n\n"
NEWEST = "Please send the Quillfeather proofs to the binder by noon."
OLD = "> An old line about the Harbor Gala and where the chairs go.\n"
PLAIN = "The Harbor Gala moves on, and here is one more line about it.\n"


@pytest.fixture
def read(env):  # noqa: F811
    """Read a mail as the app does: what the assistant was sent, the request after it, and the person's line."""
    ws, cfg, store = env

    def run(text: str):
        request_id = _watched_request(ws, store, text)
        asked = _run(ws, cfg, store, request_id)
        request = store.read().get("request", request_id).data
        return asked[0].request, request, handled.read_part_line(cfg, request)

    run.limit = cfg.dispatch.max_input_chars
    return run


def _over(line: str, limit: int) -> str:
    return line * (limit * 3 // 2 // len(line))


def test_a_reply_at_the_bottom_of_a_long_thread_is_read(read):
    sent, request, line = read(
        HEAD + "On Fri, 1 Mar 2030, Sam Ode wrote:\n" + _over(OLD, read.limit) + "\n" + NEWEST + "\n"
    )
    assert NEWEST in sent
    assert "Tilda Marlow" in sent and "Season programme" in sent, "who it is from and what about are still there"
    assert "left out here" in sent, "the assistant sees where text is missing"
    assert request["read_part"]["read"] <= read.limit < request["read_part"]["of"]
    assert "earlier messages" in line and "middle" not in line


def test_a_reply_at_the_top_of_a_long_thread_is_read_whole(read):
    sent, _, line = read(HEAD + NEWEST + "\n\nOn Fri, 1 Mar 2030, Sam Ode wrote:\n" + _over(OLD, read.limit))
    assert NEWEST in sent and "earlier messages" in line


def test_answers_between_quoted_paragraphs_are_all_read(read):
    count = 40
    quoted = OLD * (read.limit * 3 // 2 // count // len(OLD))
    body = "".join(f"{quoted}\nAnswer number {n} stands.\n\n" for n in range(count)) + NEWEST
    sent, _, _ = read(HEAD + body)
    assert NEWEST in sent
    assert all(f"Answer number {n} stands." in sent for n in range(count))


def test_a_note_above_a_long_forwarded_mail_is_read_with_the_start_of_what_was_forwarded(read):
    forwarded = (
        "---------- Forwarded message ---------\nFrom: Sam Ode <sam@example.com>\nDate: Fri, 1 Mar 2030\n"
        "Subject: Chairs\nTo: tilda@example.com\n\nThe chairs come on Tuesday.\n"
    )
    sent, _, _ = read(HEAD + NEWEST + "\n\n" + forwarded + _over(PLAIN, read.limit))
    assert NEWEST in sent and "The chairs come on Tuesday." in sent


def test_a_digest_with_its_newest_message_last_is_read_at_its_start_and_its_end(read):
    parts = [
        f"From: Writer {n} <w{n}@example.com>\nDate: Fri, {n + 1} Mar 2030\nTo: list@example.com\nSubject: Part {n}\n\n"
        + PLAIN * 60
        + f"Message {n} ends.\n\n"
        for n in range(28)
    ]
    sent, _, _ = read(HEAD + "Today's messages:\n\n" + "".join(parts))
    assert "Subject: Part 0" in sent and "Message 27 ends." in sent and "Message 14 ends." not in sent


def test_a_long_text_with_no_quotes_is_read_at_its_start_and_end_and_the_person_is_told_the_middle_was_not(read):
    half = _over(PLAIN, read.limit)
    sent, _, line = read(HEAD + "The first line stands.\n" + half + "A line in the middle.\n" + half + NEWEST)
    assert "The first line stands." in sent and NEWEST in sent and "A line in the middle." not in sent
    assert "the middle of its text" in line and "earlier messages" not in line


def test_a_mail_one_character_over_the_limit_is_read_whole(read):
    lead = HEAD + PLAIN * ((read.limit - 1000) // len(PLAIN))
    text = lead + "x" * (read.limit - len(lead) - len(NEWEST)) + "\n" + NEWEST
    assert len(text) == read.limit + 1
    sent, request, line = read(text)
    assert NEWEST in sent and PLAIN.strip() in sent and "left out here" not in sent
    assert not request.get("read_part") and line == ""


def test_the_files_on_a_long_mail_are_named_to_the_assistant_and_a_small_one_is_read(read):
    small = "Attached file: request.txt\nBook room nine.\nEnd of attached file: request.txt"
    big = f"Attached file: ledger.csv\n{_over('a,b,c,d,e,f', read.limit)}\nEnd of attached file: ledger.csv"
    # The mail's own text alone is past the limit: both files are named, and the person is told of them.
    sent, _, line = read(HEAD + _over(PLAIN, read.limit) + "\n\n" + small + "\n\n" + big)
    assert "Attached file: request.txt" in sent and "Attached file: ledger.csv" in sent
    assert "request.txt" in line and "ledger.csv" in line and "the middle of its text" in line
    # A short mail with one small file and one huge one: the small one is read whole, only the other is missed.
    sent, _, line = read(HEAD + NEWEST + "\n\n" + small + "\n\n" + big)
    assert NEWEST in sent and "Book room nine." in sent and "End of attached file: ledger.csv" in sent
    assert "ledger.csv" in line and "request.txt" not in line and "middle of its text" not in line


def test_the_file_with_the_request_comes_before_old_quoted_text(read):
    small = "Attached file: request.txt\nBook room nine.\nEnd of attached file: request.txt"
    sent, _, line = read(HEAD + NEWEST + "\n\n" + _over(OLD, read.limit) + "\n" + small)
    assert "Book room nine." in sent and "request.txt" not in line and "earlier messages" in line


@pytest.mark.parametrize(
    "body",
    [
        "x" * 200_000,
        "\n" * 200_000 + "end",
        "> a\nb\n" * 40_000,
        "On " * 60_000,
        "> " * 100_000,
        "From: a\n" * 30_000,
        "Attached file: a\n" * 12_000 + "End of attached file: a",
        "".join(f"Attached file: {n}.txt\nx\nEnd of attached file: {n}.txt\n\n" for n in range(5_000)),
    ],
    ids=["one-word", "blank-lines", "quoted-lines", "on", "quote-marks", "senders", "open-files", "many-files"],
)
def test_any_shape_stays_inside_the_limit_and_adds_up_and_takes_little_time(body):
    text = HEAD + body
    started = time.process_time()
    part = part_of(text, 40_000)
    assert time.process_time() - started < 2.0
    assert 0 < len(part.text) <= 40_000 and 0 < part.read <= len(part.text)
    assert part.of == len(text) and (part.older or part.middle or part.files)
