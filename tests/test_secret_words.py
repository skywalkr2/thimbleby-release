"""Telling a password, a code or a full account number from the many numbers that are none (design 6.7). Every value
here is made up: the card number is the one card networks publish for tests, and the account number is the example of
the standard that defines it."""

from __future__ import annotations

import json
import time

import pytest

from engine.config.schema import LanguageFile
from engine.secret_words import finder


class _Cfg:
    language = LanguageFile()


FIND = finder(_Cfg())

HOLDS = [
    ("The alarm code is 4471.", ["4471"]),
    ("Alarm code: 4471", ["4471"]),
    ("alarm code 4471", ["4471"]),
    ("4471 is the alarm code, please keep it safe", ["4471"]),
    ("The code for the side door changed", []),
    ("The door code for the side entrance is 90-31.", ["90-31"]),
    ("The new password for the shared mailbox is Blue-Kettle-93!", ["Blue-Kettle-93!"]),
    ("Username: studio\nPassword: Blue-Kettle-93\nBest,", ["Blue-Kettle-93"]),
    ("the password is “sunflower field”", ["sunflower field"]),
    ("Password: sunflower", ["sunflower"]),
    ("The wifi password is sunflower.", ["sunflower"]),
    ("The PIN (four digits) is now 7 0 4 2", ["7 0 4 2"]),
    ("Passphrase: copper tent lamp winter", ["copper tent lamp winter"]),
    ("Your one-time code:\n\n482913\n\nIt expires in 10 minutes.", ["482913"]),
    ("482 913 is your Acme verification code", ["482 913"]),
    ("Your code is 482913. Do not share it with anyone.", ["482913"]),
    ("Your confirmation code is 482913 and expires in ten minutes", ["482913"]),
    ("The API key is made_up_4fGh7Jk2Lm9Np3Qr5St8 for now", ["made_up_4fGh7Jk2Lm9Np3Qr5St8"]),
    ("Use made_up_4fGh7Jk2Lm9Np3Qr5St8 in the header", ["made_up_4fGh7Jk2Lm9Np3Qr5St8"]),
    ("https://ana:Blue-Kettle-93@files.example.com/x", ["Blue-Kettle-93"]),
    ("Pay with 4111 1111 1111 1111, exp 09/28", ["4111 1111 1111 1111"]),
    ("Pay with 4111111111111111 today", ["4111111111111111"]),
    ("Send it to GB82 WEST 1234 5698 7654 32 by Friday", ["GB82 WEST 1234 5698 7654 32"]),
    ("Account number: 0012 3456 789", ["0012 3456 789"]),
    # the everyday ways of writing a code to sign in with
    ("Your code is 493201", ["493201"]),
    ("Your code is 493 201", ["493 201"]),
    ("493201 is your code", ["493201"]),
    ("Use 493201 to sign in", ["493201"]),
    ("Enter the code 493201 to log in", ["493201"]),
    ("G-493201 is your Acme verification code", ["G-493201"]),
    ("Your confirmation code is QX7K2P. It expires in 10 minutes.", ["QX7K2P"]),
    ("Your sign-in code is QX7K2P", ["QX7K2P"]),
    ("Your verification code is QX7K2P. Sign in to see your order.", ["QX7K2P"]),
    # a list of codes, some of only letters or only digits, however its lines are marked
    (
        "Recovery codes:\nabcd-efgh\n4f9a-22bc\n9077-1188\nqwer-tyui",
        ["abcd-efgh", "4f9a-22bc", "9077-1188", "qwer-tyui"],
    ),
    ("Backup codes:\n1. 4f9a-22bc (used)\n2. 91ce-77da\n3. abcd-efgh", ["4f9a-22bc", "91ce-77da", "abcd-efgh"]),
    ("Your recovery codes:\n**4f9a22bc**\n`91ce77da`\n`abcdefgh`", ["4f9a22bc", "91ce77da", "abcdefgh"]),
    ("PINs: 4471, 88120, 902311", ["4471", "88120", "902311"]),
    ("Recovery codes\n1: 4f9a-22bc\n2: 91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    ("Recovery codes\n1 - 4f9a-22bc\n2 - 91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    ("Recovery codes:\n- [ ] 4f9a-22bc\n- [x] 91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    ("| Backup codes | |\n|---|---|\n| 1 | 4f9a-22bc |\n| 2 | 91ce-77da |", ["4f9a-22bc", "91ce-77da"]),
    (
        "Keep these backup codes somewhere safe but accessible.\n\n1. 1234 5678   6. 2345 6789\n"
        "2. 3456 7890   7. 4567 8901",
        ["1234 5678", "2345 6789", "3456 7890", "4567 8901"],
    ),
    ("Recovery codes:\nabcdef12\n4f9a22bc\n\nqwerty34\n91ce77da", ["abcdef12", "4f9a22bc", "qwerty34", "91ce77da"]),
    # a sentence that names them and ends, and codes of every kind on one line
    ("Here are your recovery codes.\n\n4f9a-22bc\n91ce-77da\n03ab-55ee", ["4f9a-22bc", "91ce-77da", "03ab-55ee"]),
    ("Save your recovery codes.\n4f9a22bc\n91ce77da", ["4f9a22bc", "91ce77da"]),
    ("Your backup codes!\n\n4f9a-22bc\n91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    ("Here are your backup codes. Keep them safe:\n\n4f9a-22bc\n91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    ("Here are the door PINs.\n4471\n8812", ["4471", "8812"]),
    ("Backup codes\nEach works once.\n\n48213977\n48213978", ["48213977", "48213978"]),
    (
        "Recovery codes: 4f9a-22bc, kqzx-wtbm, 9077-1188, 91ce-77da",
        ["4f9a-22bc", "kqzx-wtbm", "9077-1188", "91ce-77da"],
    ),
    ("Backup codes: 4f9a22bc, kqzxwtbm, 90771188. Keep them safe.", ["4f9a22bc", "kqzxwtbm", "90771188"]),
    ("The backup codes were made again on Monday.\n\n4f9a-22bc\n91ce-77da", ["4f9a-22bc", "91ce-77da"]),
    # signing in or up, with a code of letters and digits
    ("Your Steam Guard code: QX7K2", ["QX7K2"]),
    ("Welcome to Acme! Your confirmation code is K7Q9XZ. Enter it to finish creating your account.", ["K7Q9XZ"]),
    # and what stands under the list is none of it
    ("Backup codes:\n4f9a22bc\nabcdefgh\n91ce77da\n\nthursday", ["4f9a22bc", "abcdefgh", "91ce77da"]),
    ("Backup codes:\n4f9a22bc\nabcdefgh\n91ce77da\n\n48213977", ["4f9a22bc", "abcdefgh", "91ce77da"]),
    ("Backup codes:\n4f9a22bc\n91ce77da\nREQ-1204", ["4f9a22bc", "91ce77da"]),
    ("Recovery codes:\n4f9a22bc\nabcdefgh\nB12 is the room", ["4f9a22bc", "abcdefgh"]),
    ("Backup codes:\n4f9a22bc\n91ce77da\n\niPhone15\n1Password\nCOVID19", ["4f9a22bc", "91ce77da"]),
    ("Backup codes:\n4f9a22bc\n91ce77da\nOrder 48213977", ["4f9a22bc", "91ce77da"]),
    ("Backup codes:\n4f9a22bc\n91ce77da\nThursday\nRemember", ["4f9a22bc", "91ce77da"]),
    ("Subject: 493201 - your Acme code", ["493201"]),
    ("Your code is K7Q9XZ. Do not share it.", ["K7Q9XZ"]),
    # a password written short, in bold, in a tag or in brackets, or in several words
    ("pw: Blue-Kettle-93", ["Blue-Kettle-93"]),
    ("Pass: Blue-Kettle-93", ["Blue-Kettle-93"]),
    ("**Password:** Blue-Kettle-93", ["Blue-Kettle-93"]),
    ("Password: <b>Blue-Kettle-93</b>", ["Blue-Kettle-93"]),
    ("Password: (Blue-93)", ["Blue-93"]),
    ("Password: tr0ub(4)dor,3x", ["tr0ub(4)dor,3x"]),
    ("Is the alarm code still 90417?", ["90417"]),
    ("The password you need is Blue-Kettle-93", ["Blue-Kettle-93"]),
    ("password is Blue Kettle 93", ["Blue Kettle 93"]),
    ("Mailbox password is Red Lamp 77", ["Red Lamp 77"]),
    ("Wi-Fi: StudioNet / Green-Lamp-55", ["Green-Lamp-55"]),
    ("Alarm code | 90417 |", ["90417"]),
    ("Straße: der code for the side door is 90417", ["90417"]),
    # what a code opens
    ("The code for the side door is 90417", ["90417"]),
    ("Safe: 12-34-56", ["12-34-56"]),
    ("The combination is 12-34-56", ["12-34-56"]),
    ("The code to the gate is 2580", ["2580"]),
    ("Sign in with 493201", ["493201"]),
    ("Password -> Blue-Kettle-93", ["Blue-Kettle-93"]),
    # several after one word
    ("Backup codes: 1234 5678, 2345 6789, 3456 7890", ["1234 5678", "2345 6789", "3456 7890"]),
    ("Recovery codes:\n1) 1234-5678\n2) 2345-6789\n", ["1234-5678", "2345-6789"]),
    ("PINs: 4471 and 8812", ["4471", "8812"]),
    (
        "Recovery codes:\n4f9a-22bc\n91ce-77da\n03ab-55ee\n5d2e-88f1",
        ["4f9a-22bc", "91ce-77da", "03ab-55ee", "5d2e-88f1"],
    ),
    (
        "Recovery codes:\n4f9a-22bc  91ce-77da\n03ab-55ee\t5d2e-88f1",
        ["4f9a-22bc", "91ce-77da", "03ab-55ee", "5d2e-88f1"],
    ),
    ("Backup codes: 8f3k2m1p, q9w8e7r6, 1a2b3c4d.", ["8f3k2m1p", "q9w8e7r6", "1a2b3c4d"]),
    ("Backup codes: 12345678 23456789 34567890", ["12345678 23456789 34567890"]),
    ("Passwords: Blue93x, Green94y and a new one on Monday", ["Blue93x", "Green94y"]),
    ("Recovery phrase:\n1 copper\n2 tent\n3 lamp\n4 winter\nKeep it.", ["1 copper\n2 tent\n3 lamp\n4 winter"]),
    ("Your code for Acme is 493201", ["493201"]),
    ("Enter the code 493201 to continue", ["493201"]),
    ("Enter this code: 493201", ["493201"]),
    ("Enter this code:\n\n493 201\n", ["493 201"]),
    ("This is your code 493201", ["493201"]),
    ("Use this code to sign in\n\n493201", ["493201"]),
    ("Acme code 493201. Valid for 5 minutes.", ["493201"]),
    ("The door's code is 4471", ["4471"]),
    ("The key code is 4471", ["4471"]),
    ("Alarm: 4471", ["4471"]),
    ("SG" + ".MadeUp1b2C3d4E5f6G7.h8I9j0K1l2M3n4O5p6Q7r8", ["SG" + ".MadeUp1b2C3d4E5f6G7.h8I9j0K1l2M3n4O5p6Q7r8"]),
    ("Recovery phrase:\n1. copper\n2. tent\n3. lamp\n4. winter\nKeep it.", ["1. copper\n2. tent\n3. lamp\n4. winter"]),
    # keys, and tokens in links
    ("Use AKIA" + "MADEUPKEY1234567 for the upload", ["AKIA" + "MADEUPKEY1234567"]),
    ("The map key AIza" + "SyMadeUp1b2C3d4E5f6G7h8I9j0K1l2M3n4", ["AIza" + "SyMadeUp1b2C3d4E5f6G7h8I9j0K1l2M3n4"]),
    ("github_pat_" + "11MADEUP0123456789_abcdefGHIJKL", ["github_pat_" + "11MADEUP0123456789_abcdefGHIJKL"]),
    (
        "eyJ" + "hbGciOiJtYWRl.eyJzdWIiOiIxMjM0In0.dBjftJeZ4CVP",
        ["eyJ" + "hbGciOiJtYWRl.eyJzdWIiOiIxMjM0In0.dBjftJeZ4CVP"],
    ),
    ("Authorization: Bearer 4fGh7Jk2Lm9Np3Qr5St8", ["4fGh7Jk2Lm9Np3Qr5St8"]),
    ("aws_secret_access_key=4fGh7Jk2Lm9Np3Qr5St8/x", ["4fGh7Jk2Lm9Np3Qr5St8/x"]),
    ("https" + "://example.com/login?token=4fGh7Jk2Lm9Np3Qr5St8", ["4fGh7Jk2Lm9Np3Qr5St8"]),
    ("Reset your password: https" + "://example.com/reset?token=4fGh7Jk2Lm9Np3Qr5St8", ["4fGh7Jk2Lm9Np3Qr5St8"]),
    ("Join https" + "://meet.example.com/j/88?pwd=Bl93x", ["Bl93x"]),
    # cards and accounts written other ways
    ("Pay with 4111.1111.1111.1111", ["4111.1111.1111.1111"]),
    ("Pay with 4111  1111  1111  1111", ["4111  1111  1111  1111"]),
    ("Pay with 4111\u00a01111\u00a01111\u00a01111", ["4111\u00a01111\u00a01111\u00a01111"]),
    ("Order paid by card 4111 1111 1111 1111", ["4111 1111 1111 1111"]),
    ("Customer card: 4111 1111 1111 1111", ["4111 1111 1111 1111"]),
    ("Send it to gb82 west 1234 5698 7654 32 by Friday", ["gb82 west 1234 5698 7654 32"]),
    ("GB82-WEST-1234-5698-7654-32", ["GB82-WEST-1234-5698-7654-32"]),
    ("Account no. 12345678", ["12345678"]),
    ("Acct # 12345678", ["12345678"]),
]

ORDINARY = [
    # ids a program made that pass an account number's check digits: no such country, not its length, or five groups
    "db894ede05514e6aa9be5be7878829eb",
    "ba98a5d524a48c95",
    "bb6c8672-97fa-41cc-be58-fcbda0368356",
    "IT asked everyone to change their passwords this week.\n\nThese two orders are late\n48213977\n48213978",
    "Everyone has to change their passwords.\n\n48213977\n48213978",
    "Agenda: passwords and access\n\nFlights\nDL1204\nDL1377",
    "Reset your passwords\n\nFlights\nDL1204\nDL1377",
    "Your PINs are in the post.\n\nCall Ana or Ben\n5551 2340\n5551 2341",
    "We spoke about access codes for the new door.\nORD12345\nORD12346",
    "Your Acme confirmation code is QX7K2P. Flight AC1204 leaves at 9:15.",
    "Your confirmation code is QX7K2P. Sign in to manage your booking.",
    "Your code is SAVE20",
    "Here's your code: WELCOME10",
    "Your code for the workshop is WS2026",
    "The passwords were reset today.\n\nInvoices:\n48213977\n48213978",
    "Recovery codes are in the safe.\n\n- 4471 boxes\n- 8812 lids",
    "Your tracking number is 1Z999AA10123456784.",
    "Tracking: 9400 1000 0000 0000 0000 00, out for delivery",
    "Parcel 4111111111111111 left the depot",
    "Order number 112-3345566-7788990 has shipped",
    "Order #48213977 is confirmed",
    "Your booking code is XKQ7P2. Check-in opens a day before.",
    "Your booking code is 482913, sign in to manage the trip",
    "Flight BA 117 leaves at 18:05 from gate B14",
    "Confirmation 48213977 for two nights",
    "Call me on +1 (555) 010-4471 after 3",
    "Phone: 555 010 4471",
    "We're in room 204, floor 2",
    "Gate 14 closes at 17:40",
    "The office is at 44 Lamp Street, Springfield 62704",
    "Postcode SW1A 1AA",
    "Zip code 62704",
    "The area code is 415",
    "The dress code is smart casual",
    "The discount code is SPRING20",
    "Your password expires on 12 May",
    "The password is due to change on 12/05/2026",
    "The password was reset. Nobody has asked for the new one.",
    "The PIN is required at the door",
    "Password: required",
    "Which access code do we use for the side door?",
    "The access code changed on 3 March, ask Ana for it",
    "Please change the alarm code before Friday 14:30",
    "The PIN is 4 digits long",
    "The card ending in 4471 was charged $1,250.00",
    "Account number ending 4471",
    "Invoice 2026-0113, total 4,111.11",
    "The meeting ID is 812 3456 7890",
    "ISBN 9780306406157",
    "Budget code 4471 covers the paper",
    "The combination is unusual",
    "The combination of 300 chairs and 40 tables is too much",
    "Turn to page 4471 of the code of practice",
    "Promo code 20262026 valid for 3 days",
    "Discount code: 445566, valid for 2 weeks",
    "Your discount code is 445566",
    "Zip code: 62704, log in to update",
    "Error code 4041 when I log in",
    "Project code 445566. Sign in sheet at the door",
    "The country code is 0044, log in to change it",
    "Our PIN 12345 on the map",
    "Bowling pin 300",
    "pin 10x15 cards to the board",
    "Backup code 200 lines",
    "The password is Monday.",
    "Pin 3 posters on the wall",
    "Rotate the API key every 90 days",
    "Boarding pass: A4471X",
    "Door: 2026-12-24",
    "Alarm: 06:30",
    "Login: ana93",
    "Use 3000 sheets to print it",
    "Office: 1204",
    "Password: ________________________________",
    "Front door: 9876 5432",
    "Storage: 2048 GB",
    "We pass: 300 people",
    "Your code of conduct is 2026 edition",
    "The code for office supplies is 4471",
    "Enter 2027 and get in shape",
    "Your student code is 445566",
    "Your code for the discount is 445566",
    "Use the code of the room: 12 chairs",
    "The rooms are 204 and 205, 30 chairs in each",
    "Passwords: ask Ana, she has 12 of them",
    "See https" + "://example.com/p?key=summary-page",
]


@pytest.mark.parametrize(("text", "values"), HOLDS)
def test_a_password_a_code_or_an_account_number_is_found_whole(text, values):
    assert [s.value for s in FIND.find(text)] == values


@pytest.mark.parametrize("text", [text for text, _ in HOLDS])
def test_the_quick_look_over_a_whole_workspace_passes_none_by(text):
    assert FIND.may_hold(text) and FIND.may_hold(json.dumps({"text": f"Hello\n{text}"}, ensure_ascii=False))


@pytest.mark.parametrize("text", ORDINARY)
def test_a_number_that_names_a_parcel_a_booking_a_place_or_a_phone_is_no_secret(text):
    assert [s.value for s in FIND.find(text)] == []


KNOWN = "The alarm code is 90417. The old one was 447. Booking PIN: 482 913. Password: sunflower\nThe door code is 1015"


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("Use 90417 to get in", ["90417"]),
        ("Use 90-417 or 90 417 to get in", ["90-417", "90 417"]),
        ("9\u00a00417 and 90\u2011417 and 90\u200b417", ["9\u00a00417", "90\u2011417", "90\u200b417"]),
        ("Use 482913 to get in", ["482913"]),
        ("Straße, use 90417 to get in.", ["90417"]),
        ("Weiß, heiß, Spaß, Fuß, groß: use 90417 to get in.", ["90417"]),
        ("code-90417", ["90417"]),
        ("The password? Try sunflower", ["sunflower"]),
        ("A sunflower stands by the door", []),
        ("REQ-90417 and 1Z-90417 and 1904178", []),
        ("It came to 90,417 in all", []),
        ("We expect 10-15 people, room 1015.", ["1015"]),
        ("Enter 10-15 at the door", ["10-15"]),
    ],
)
def test_a_known_value_is_found_bare_and_respelt_at_its_own_place_in_the_text(text, values):
    assert [s.value for s in FIND.alone(text, FIND.find(KNOWN))] == values


#: Ways to run a word into the next with no space between.
JOINERS = [
    "\u2014",
    ":",
    "=",
    "|",
    "\u2192",
    "-",
    "/",
    ",",
    " ",
    ": ",
    "\n",
    "(",
    "**",
    "is",
    " is ",
    "_",
    "&",
    "<b>",
    "?",
]


def test_no_run_of_words_takes_long_to_read():
    """Each word that marks a value, with each mark that can join it to the next, over a hostile message."""
    lists = (
        "labels",
        "phrase_labels",
        "account_labels",
        "code_labels",
        "short_labels",
        "pair_labels",
        "place_labels",
        "lock_labels",
    )
    slow = {}
    for label in dict.fromkeys(min(FIND.words[name], key=len) for name in lists):
        for joiner in JOINERS:
            text = (label + joiner) * (25_000 // len(label + joiner))
            begun = time.process_time()
            FIND.find(text)
            if (took := time.process_time() - begun) > 0.5:
                slow[label, joiner] = round(took, 1)
    assert slow == {}


def test_a_long_list_of_values_after_one_word_is_read_in_a_moment():
    lists = (
        "backup codes: " + "1234," * 20_000,
        "backup codes: " + "1234, " * 16_000,
    )
    for text in (*lists, "password:" * 11_000 + "Blue-Kettle-93"):
        begun = time.process_time()
        found = FIND.find(text)
        assert time.process_time() - begun < 6 and found
    for text in ("codes 4471 " * 9_000, "recovery codes. 4471 " * 5_000):
        begun = time.process_time()
        FIND.find(text)
        assert time.process_time() - begun < 6
