"""Each fix proves its whole family (S-0807): a table over generated shapes, so the near variant of a fixed case is
already in it. Three families: how a text credits the assistant, what is and is not a code or a phone number, and (in
`web/src/components/SafeText.test.tsx`) the forms an outside link takes. Names come from the shipped defaults and
generated words; nothing here is a person's or an organization's."""

from __future__ import annotations

import itertools

import pytest

from engine import outward
from engine.related_mail import references_in
from engine.signature_contact import phones_in

NAMES = ["Assistant", outward.DEFAULT_NAME, "Bramble"]  # the last one a name the person gave the assistant

# ---- how a text credits the assistant ------------------------------------------------------------------------------

CREDITING = (
    "{n} says the date moved",
    "According to {n}, the date moved",
    "{n}'s analysis shows it slips",
    "{n}’s analysis shows it slips",
    "{n}'s latest notes are attached",
    "Drafted with {n}",
    "Drafted by {n}",
    "Written with {n}",
    "Per {n}, it slips",
    "Thanks to {n} for the summary",
    "Source: {n}",
    "{n} noted that the date moved",
    "{n}, 12/3: the date moved",
    "With help from {n}",
)
PLAIN = (
    "I'll copy {n} from accounts",
    "Can we meet on Monday, {n}?",
    "Ask {n} about the meeting",
    "Please send {n} the file",
    "Hello {n}, the date moved",
)
FRAMES = (
    "{x}",
    "{x}.",
    "Hi all,\n\n{x}\n\nThanks",
    "Earlier today. {x}",
    "{x}  ",
    "  {x}",
)
CASES = (str, str.upper, str.lower)


def _shapes(templates):
    for name, template, frame, case in itertools.product(NAMES, templates, FRAMES, CASES):
        yield name, case(frame.format(x=template.format(n=name)))


@pytest.mark.parametrize("name, text", list(_shapes(CREDITING)))
def test_every_crediting_shape_credits_the_name_however_it_is_framed_or_cased(name: str, text: str) -> None:
    assert outward.name_in(text, [name], attribution_only=True) is not None, text


@pytest.mark.parametrize("name, text", list(_shapes(PLAIN)))
def test_no_plain_mention_credits_the_name_however_it_is_framed_or_cased(name: str, text: str) -> None:
    assert outward.name_in(text, [name], attribution_only=True) is None, text


# ---- what is a code, and what is a number --------------------------------------------------------------------------

LETTERS = ("ABC", "XJ", "QRST", "PNR", "ZK")
DIGITS = ("48213", "9071", "123456", "0042")
CODES = {f"{a}{sep}{d}" for a, d, sep in itertools.product(LETTERS, DIGITS, ("", "-"))} | {
    f"{d}{a}" for a in ("K", "XZ") for d in ("48213", "9071")
}


@pytest.mark.parametrize("code", sorted(c for c in CODES if len(c.strip("-")) >= 6))
def test_a_code_of_letters_and_digits_is_found_in_either_case_and_in_a_sentence(code: str) -> None:
    for text in (f"Your booking {code} is confirmed.", f"booking {code.lower()}!", f"({code})", f"Ref:{code}."):
        assert code.strip("-") in references_in(text), text


NOT_CODES = (
    # phone numbers, as written in many places
    "call 0123456789", "call +44 20 7946 0958", "call (555) 010-4477", "call 555.010.4477", "call 555-010-4477",
    "call +1 555 010 4477", "call 555 010 4477 ext 12", "call 00441234567890",
    # dates, compact and spaced
    "on 20261210", "on 2026-12-10", "on 10-12-2026", "on 12/10/2026", "on 10.12.2026", "on 2026/12/10", "on 10122026",
    # periods
    "in 2026-Q4", "in Q4-2026", "in H1-2026", "in FY2026", "in FY-26",
    # words with a small number, a label or an amount with its number
    "about COVID19", "about COVID-19", "in ROOM101", "paid USD1500", "version V2", "page 12 of 30",
)  # fmt: skip


@pytest.mark.parametrize("text", NOT_CODES)
def test_a_phone_number_a_date_a_period_or_a_word_with_a_number_is_never_a_code(text: str) -> None:
    assert references_in(text) == set(), text


PHONES = (
    "0123456789", "+44 20 7946 0958", "(555) 010-4477", "555.010.4477", "555-010-4477", "+1 555 010 4477",
    "555 010 4477",
)  # fmt: skip
NOT_PHONES = ("2026-12-10", "10/12/2026", "10.12.2026", "12/10/26", "2026", "room 101", "page 12")


@pytest.mark.parametrize("number", PHONES)
def test_a_phone_number_in_a_signature_line_is_found_as_written(number: str) -> None:
    for line in (f"Tel: {number}", f"{number}", f"Mobile {number} (direct)"):
        assert [w for w, _ in phones_in([line], 7)] == [number], line


@pytest.mark.parametrize("text", NOT_PHONES)
def test_a_day_a_year_a_room_or_a_page_in_a_signature_is_not_a_phone_number(text: str) -> None:
    assert phones_in([text, f"Dated {text}"], 7) == []
