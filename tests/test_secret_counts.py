"""How often the look for passwords and codes is right, counted in both directions over everyday texts (design 6.7).

A rule that finds one more kind of list may start to hide order numbers, and one that spares them may miss a list. So
both are counted here: what must be left out and wasn't, and what must be kept and was hidden. A change that makes
either worse fails; never move a case out to make one pass.
Every value is made up by a fixed seed."""

from __future__ import annotations

import random
import string
import time

import pytest

from engine.config.schema import LanguageFile
from engine.secret_words import finder


class _Cfg:
    language = LanguageFile()


FIND = finder(_Cfg())
_LOWER, _UPPER, _DIGITS = string.ascii_lowercase, string.ascii_uppercase, string.digits

#: The kinds of code a service lists: which characters, and how many between the hyphens or spaces.
KINDS = {
    "digits 4 4": (_DIGITS, (4, 4), " "),
    "digits 8": (_DIGITS, (8,), ""),
    "digits 6": (_DIGITS, (6,), ""),
    "small 4-4": (_LOWER + _DIGITS, (4, 4), "-"),
    "capital 8": (_UPPER + _DIGITS, (8,), ""),
    "hex 24": ("0123456789abcdef", (24,), ""),
    "hex 5-5": ("0123456789abcdef", (5, 5), "-"),
}
#: What stands over a list of codes. Each is asked with every kind and with the codes right under it or a line lower.
HEADINGS = [
    "Recovery codes",
    "Backup codes:",
    "Your recovery codes",
    "Your new backup codes",
    "Here are your recovery codes.",
    "Here are your backup codes:",
    "Keep these backup codes somewhere safe",
    "Save these recovery codes.",
    "Recovery codes for Acme",
    "Your backup codes for Google",
    "Backup codes - Google",
    "Backup codes for Google",
    "Your recovery codes are ready.",
    "Use these backup codes when you have no phone.",
    "You can use each of these backup codes once",
    "Acme recovery codes (10)",
    "Your two-factor recovery codes",
    "New backup codes were made for your account",
    "Below are ten backup codes",
    "Print your recovery codes",
    "| # | Recovery codes |",
    "Door PINs for the studio",
    "The new door codes for the studio",
    "Alarm codes",
]
#: Lines that speak of a password and name no list. What stands under them is something else.
MENTIONS = [
    "IT asked everyone to change their passwords this week.",
    "Please change your passwords.",
    "Your PINs are in the post.",
    "We talked about access keys for the studio.",
    "The passwords were reset today.",
    "Passwords expire on Friday.",
    "Ana will send the PINs later.",
    "Do not share passwords.",
    "New policy on passwords and PINs from Monday.",
    "We reset all passwords last night.",
    "Ask Ben about the passwords and the invoices.",
]
NUMBERS = [
    "48213977\n48213978",
    "DL1204\nDL1377",
    "5551 2340\n5551 2341",
    "4471\n4472",
    "204A\n205B",
    "AB-1204\nAB-1377",
    "REQ-1204\nREQ-1205",
    "1250\n1300",
    "1Z999AA10123456784\n1Z999AA10123456785",
    "62704\n62705",
    "A26-004471\nA26-004472",
    "WH-1000XM5\nWH-1000XM4",
]
TOPICS = ["Orders", "These two are late", "Parts we need", "Invoices"]


#: Headings a list of codes stands under, from an outside check of this rule: every code of every kind is found.
MORE_HEADINGS = [
    "Here are your recovery codes.\n",
    "Here are your recovery codes!\n\n",
    "Here are your recovery codes, one per line\n",
    "Recovery codes for Acme\n",
    "Recovery codes for GitHub\n\n",
    "Backup codes for ana@example.com\n",
    "Your backup codes for Google\n",
    "Google Account backup codes\n",
    "Google backup codes (Ana)\n",
    "My Google account backup codes\n",
    "Ana's new GitHub recovery codes\n",
    "My new two-factor backup codes for Acme\n",
    "Your recovery codes are ready.\n\n",
    "Your new recovery codes are ready\n\n",
    "These are your new backup codes.\n",
    "Your backup codes!\n",
    "Your two-factor recovery codes.\n",
    "We made new recovery codes for you.\n\n",
    "You asked for new backup codes.\n\n",
    "You have generated new recovery codes.\n\n",
    "Backup codes (Google)\n",
    "Backup codes - Google\n",
    "Backup codes, Google\n",
    "Backup codes 2026\n",
    "New backup codes from Google\n",
    "Recovery codes from the Acme site\n",
    "Your backup codes are listed here.\n\n",
    "Your recovery codes, Ana\n",
    "Use these backup codes when you have no phone.\n",
    "Use one of these backup codes if you lose your phone\n\n",
    "These recovery codes let you sign in without your phone.\n\n",
    "Treat your recovery codes like a password.\n\n",
    "## GitHub recovery codes\n\n",
    "Door PINs for the studio\n",
    "The new door codes\n",
    "The new door codes for the studio\n",
    "The door codes for the studio are\n",
    "Alarm codes, studio and shop\n",
]
#: Lines that speak of passwords and codes and start no list, from the same check.
SPOKEN_OF = [
    "Reset your passwords",
    "New passwords",
    "Change passwords",
    "Passwords done",
    "Update the PINs",
    "Alarm codes changed",
    "Door codes",
    "Check the login codes",
    "Order new access keys",
    "Renew API keys",
    "Print door codes",
    "Sort out passwords",
    "Ana: passwords",
    "Passwords and orders",
    "PINs to change",
    "Shared passwords",
    "Passwords, orders",
    "Hand out access codes",
    "Old passwords",
    "Ask Ben about passwords",
    "Save the passwords",
    "Keep passwords safe",
    "Copy the access keys",
    "Here is the plan for passwords",
    "Access codes for the studio",
]
#: What stands below one of them, under a heading or after a sentence of its own.
BELOW = ["48213977\n48213978", "#48213977\n#48213978", "ORD-48213\nORD-48214", "REQ-1204\nREQ-1205", "DL1204\nDL1377"]
BELOW += ["5551 2340\n5551 2341", "555 201 4471\n555 201 4472", "2026-12-24\n2027-01-14", "20261224\n20270114"]
BELOW += ["4500\n4800", "1204\n1205", "2026\n2027", "AB12045\nAB12046"]


def _values(text: str) -> list[str]:
    return [s.value for s in FIND.find(text)]


def _codes(kind: str, rng: random.Random, many: int = 10) -> list[str]:
    chars, sizes, mark = KINDS[kind]
    return [mark.join("".join(rng.choice(chars) for _ in range(n)) for n in sizes) for _ in range(many)]


@pytest.mark.parametrize("kind", KINDS)
def test_a_list_of_codes_is_left_out_whole_under_everyday_headings(kind):
    rng, missed = random.Random(7), []
    for heading in HEADINGS:
        for between in ("\n", "\n\n"):
            for _ in range(5):
                codes = _codes(kind, rng)
                if _values(heading + between + "\n".join(codes)) != codes:
                    missed.append(heading)
    assert missed == []  # of 240


@pytest.mark.parametrize("kind", KINDS)
def test_a_list_of_codes_is_found_under_every_heading_of_the_outside_check(kind):
    rng = random.Random(11)
    missed = []
    for heading in MORE_HEADINGS:
        codes = _codes(kind, rng, 6)
        found = _values(heading + "\n".join(codes))
        if not all(any(c in f for f in found) for c in codes):
            missed.append(heading)
    assert missed == []


@pytest.mark.parametrize("name", FIND.words["list_labels"])
def test_every_name_a_list_of_codes_goes_by_finds_a_plain_list(name):
    text = f"{name.capitalize()}s for Netflix\n48213977\n55120388\n90417721"
    assert [s.value for s in FIND.find(text)] == ["48213977", "55120388", "90417721"]


def test_numbers_under_a_heading_or_a_sentence_of_their_own_are_kept_whatever_line_is_above():
    between = ["\n\nOrders to chase\n", "\nBen has them.\n"]
    texts = [f"{line}{own}{numbers}" for line in SPOKEN_OF for own in between for numbers in BELOW]
    assert [t for t in texts if _values(t)] == []


@pytest.mark.parametrize("mark", [", ", "; "])
def test_a_list_of_codes_on_one_line_is_left_out_whole(mark):
    rng, missed = random.Random(11), []
    for kind in KINDS:
        for heading in ("Recovery codes: ", "Your backup codes are: ", "Backup codes for Google: "):
            for _ in range(10):
                codes = _codes(kind, rng)
                if _values(heading + mark.join(codes)) != codes:
                    missed.append((heading, kind))
    assert missed == []  # of 210


def test_ordinary_numbers_after_a_mention_of_passwords_are_kept():
    under = [(m, n) for m in MENTIONS for n in NUMBERS for gap in ("\n", "\n\n") if _values(m + gap + n)]
    own = [(m, n) for m in MENTIONS for n in NUMBERS for t in TOPICS if _values(f"{m}\n\n{t}\n{n}")]
    assert under == []  # of 264
    assert own == []  # of 528


#: With these on file, everyday words are codes too.
ON_FILE = (
    "The wifi password is sunflower. The laptop password is coffee. The login for the portal: ana / spring. "
    "The safe code is 731. The gate code is 1987. The door code is 1234. The alarm code is 2026."
)
KEPT = [
    "Drinks: coffee",
    "Room: 731",
    "Season: spring",
    "Theme: sunflower",
    "Tea / coffee",
    "Confirm the dress code for spring",
    "Send the login page and the sunflower photo",
    "Pass the coffee",
    "The spring sale starts on Monday",
    "Order coffee for 12",
    "Call extension 731",
    "Plan for 2026",
    "Budget: 731 for paint",
    "Founded in 1987",
    "Pick sunflower or coffee for the wall",
    "Unit 731 needs new tiles",
    "Page 731 of the catalog",
    "Log in and check the spring rota",
    "Reminder for 2026-10-22 21:00",
]
LEFT_OUT = [
    "The wifi password is sunflower.",
    "Sunflower is the wifi password",
    "The password is still coffee",
    "The safe opens with 731.",
    "1987 opens the gate",
    "Gate 1987",
    "Enter 1234 at the door",
    "The alarm wants 2026",
]


def _known(text: str, around: str | None = None) -> bool:
    return any(True for _ in FIND.alone(text, FIND.find(ON_FILE), around=around))


def test_an_ordinary_word_that_is_also_a_password_stays_in_what_nobody_is_asked_about():
    assert [t for t in KEPT if _known(t)] == []


def test_a_plain_word_password_is_known_where_its_line_says_so():
    assert [t for t in LEFT_OUT if not _known(t)] == []


def test_the_yes_asks_about_a_plain_word_password_anywhere_in_a_message_about_signing_in():
    for text in ("StudioHart: sunflower", "It is sunflower.", "Home / sunflower"):
        assert _known(text, f"How to get on the wifi\n{text}"), text
    assert not _known("Reminder for 2026-10-22 21:00", "Reset the wifi password\nReminder for 2026-10-22 21:00")


@pytest.mark.parametrize("said", ["The wifi password is {}.", "The wifi password: {}", "The passphrase is {}"])
def test_a_password_of_several_words_is_found(said):
    for value in ("Correct Horse Battery", "Tulip Garden Seven", "Orange Boat House"):
        assert _values(said.format(value)) == [value]


SLOW = {
    "labels over code lines": ("pins " * 10 + "\nabcd\n1a2b\n", None),
    "labels beside a word": ("pins test\n1a2b data\n", None),
    "a name on every other line": ("pins\n1a2b\n", None),
    "backup codes on every line": ("Your backup codes for the shop\n4822 1199\n", None),
    "one known word many times": ("The sunflower password ", "sunflower"),
    "a known word far from its name": ("sunflower and more ", "sunflower"),
}


@pytest.mark.parametrize("name", SLOW)
def test_a_long_text_takes_a_moment_however_it_repeats(name):
    """The time grows with the length of the text and not with its square: 60,000 characters is the longest read."""
    piece, known = SLOW[name]

    def took(length: int) -> float:
        text = piece * (length // len(piece))
        begun = time.process_time()
        if known is None:
            FIND.find(text)
        else:
            list(FIND.alone(text, FIND.find(f"The wifi password is {known}."), around=text))
        return time.process_time() - begun

    longest = took(60_000)
    # A slow machine takes longer; there the time may grow with the length (4 times), never with its square (16).
    assert longest < 4 or longest < min(12, 8 * took(15_000))
