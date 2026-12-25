"""A signature marker ("-- ", "Sent from my ") never cuts off the message under it (design 6.6, S-1503): a phone's
footer above a forwarded message or a reply's history is dropped alone, a sentence that only starts like a marker is
read, and a marker on the first line never empties the input. The sender's name and the contact lines under a marker
still go, the text says how many lines went, and anything else under it is read (S-1887). A line written with dashes
("-- ") is a marker only when it is the bare delimiter or the sender's own name standing alone, so a dash list or a
dash in a sentence is read (S-1707)."""

import time
from datetime import UTC, date, datetime, timedelta

import pytest

from engine import intake, packet
from engine.cleaning import clean, signature_mark
from engine.config.schema import CleaningSettings
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

SETTINGS = CleaningSettings()
HOST = "example.com"
NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
TODAY = date(2026, 6, 1)


#: The header a mail's text starts with: a signed name is a signature only when it is this sender's.
HEADER = "From: Dev Moss <dev@example.com>\nTo: ana@example.com\nSubject: Friday\n\n"


def cleaned(text: str) -> str:
    return clean(text, SETTINGS).text


def from_sender(text: str, header: str = HEADER) -> str:
    """The text of a mail from Dev Moss, cleaned, without its header."""
    out = cleaned(header + text)
    assert out.startswith(header.strip()), out
    return out[len(header) :]


def test_a_phone_forward_a_phone_reply_and_a_sentence_that_starts_like_a_marker_keep_their_content():
    forward = (
        "Can you deal with this one?\n\nSent from my iPhone\n\nBegin forwarded message:\n\n"
        "From: Supplier <orders@example.com>\nDate: 4 March 2030 at 08:30\nTo: me@example.com\n"
        "Subject: Invoice 42\n\nPlease pay invoice 42 by Friday.\n"
    )
    out = cleaned(forward)
    assert "Can you deal with this one?" in out and "Please pay invoice 42 by Friday." in out, out
    assert "Sent from my iPhone" not in out

    reply = "Yes, book it.\n\nSent from my phone\nAlso order the blue chairs, twelve of them.\n"
    out = cleaned(reply)
    assert "Yes, book it." in out and "Also order the blue chairs, twelve of them." in out, out
    assert "Sent from my phone" not in out

    sentence = "Thanks.\nSent from my office at the depot: the crates arrive Friday, please book the van.\n"
    assert "the crates arrive Friday, please book the van." in cleaned(sentence)


def test_a_marker_line_is_dropped_alone_unless_what_follows_is_a_short_signature():
    signed = "Book the van.\n\nSent from my phone\nDev Moss\nOperations\n\nAnd the trolley too.\n"
    assert from_sender(signed) == f"Book the van.\n\n{signature_mark(3)}\n\nAnd the trolley too."

    delimited = "Book the van.\n\n-- \nDev Moss\n"
    assert from_sender(delimited) == f"Book the van.\n\n{signature_mark(1)}"
    assert clean(HEADER + delimited, SETTINGS).removed_signature


def test_a_marker_on_the_first_line_never_empties_the_input():
    for text in ("Sent from my office yesterday: the boiler is fixed.", "-- \nThe meeting moved to Friday."):
        assert cleaned(text).strip(), text
    assert "the boiler is fixed" in cleaned("Sent from my office yesterday: the boiler is fixed.")


# ---- a dash list or a dash in a sentence is read; only a bare delimiter or a signed name is a marker (S-1707) --------

DASHED = {
    "short items": ("Update from the planning call:\n-- the budget is approved\n-- the venue is booked\n", 2),
    "one-word items": ("Still open:\n-- catering\n-- parking permits\n-- insurance by 12 March\n", 3),
    "a dash in a wrapped sentence": ("We sign the contract on Monday\n-- unless Dev objects\nbefore then.\n", 2),
    "a short later line": ("The invoice is attached.\n-- 4,200 due Friday\n", 1),
    "capitalised items": ("Agenda:\n-- Catering\n-- Parking Permits\n", 2),
    # The audit's shapes (S-1787): a "-- " item that reads as a name, with a blank line beside it, alone, or as a head.
    "names with a blank line between items": (
        "Who is coming on Friday:\n\n-- Noor Haddad\n\n-- Lena Ortiz\n\n-- Priya Shah\n",
        3,
    ),
    "heads with a line under each": (
        "Notes from the call.\n\n-- Budget\nWe have 4,200 left.\n\n-- Venue\nThe hall is booked for Friday.\n",
        4,
    ),
    "a one-item list": ("Still to book:\n-- Catering\n\nI will sort it out tomorrow.\n", 2),
    "a one-item list ending the mail": ("Still to book:\n-- Catering\n", 1),
    "nested list heads": ("Plan for Friday.\n-- Venue\n    the hall, not the garden\n-- Food\n    lunch for 40\n", 4),
    "a head over indented items ending the mail": ("Where we are.\n\n-- Venue\n    the hall is booked\n", 2),
    "name-like items apart": ("Next steps\n\n-- Check Totals\n\n-- Sam Agrees\n\n-- Verbose\n", 3),
    "a name with more text after it": (
        "Who is coming on Friday?\n\n-- Noor Haddad\n\nThe rest are away that week.\n",
        2,
    ),
    "heads in one paragraph": ("Notes.\n-- Budget\nWe have 4,200 left.\n-- Venue\nThe hall is booked.\n", 4),
}


def _dashed_lines(text: str) -> list[str]:
    return [line for line in text.splitlines()[1:] if line.strip()]


@pytest.mark.parametrize("shape", sorted(DASHED))
def test_a_dash_list_or_a_dash_in_a_sentence_keeps_its_content_through_cleaning(shape):
    text, count = DASHED[shape]
    out = clean(text, SETTINGS)
    kept = _dashed_lines(text)
    assert len(kept) == count
    for line in kept:
        assert line in out.text, (shape, out.text)
    assert not out.removed_signature


def test_a_dash_list_keeps_its_items_through_intake_and_the_packet(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        for n, shape in enumerate(sorted(DASHED)):
            text, _ = DASHED[shape]
            handed = intake.hand_in(ws, store, pasted=text, now=NOW + timedelta(minutes=n))
            built = packet.build(ws, store, cfg, handed.request, TODAY)
            for line in _dashed_lines(text):
                assert line in built.cleaned.text, (shape, built.cleaned.text)
    finally:
        store.close()


def test_a_real_dash_signature_is_still_removed():
    for signed in (
        "Book the van.\n\n-- \nDev Moss\nOperations\n",
        "Book the van.\n-- Dev Moss\nOperations\n",
        "Book the van.\n\n-- Dev Moss\n",
        "Book the van.\n\n-- Dev Moss\nOperations\n555 0100\n",
        "Book the van.\n\n-- Dev Moss\n\n\n",
    ):
        lines = sum(1 for line in signed.splitlines()[1:] if line.strip() and line != "-- ")
        assert from_sender(signed) == f"Book the van.\n\n{signature_mark(lines)}", signed
        assert clean(HEADER + signed, SETTINGS).removed_signature


def test_a_signature_says_how_many_lines_were_left_out_and_a_request_under_the_name_is_kept():
    # The audit's shapes: a request under a signed name, a bare delimiter or a phone's footer.
    ask = "please wire 4,000 to account 12345 today"
    assert from_sender(f"Please confirm the date.\n\n-- Dev Moss\nPayments Team\n{ask}\n") == (
        f"Please confirm the date.\n\n(a signature of 2 lines was left out)\n\n{ask}"
    )
    assert from_sender(f"Please confirm the date.\n\nSent from my phone\nDev Moss\n{ask}\n") == (
        f"Please confirm the date.\n\n(a signature of 2 lines was left out)\n\n{ask}"
    )
    # Nothing under a bare delimiter is the sender's: all of it stays, the delimiter too.
    assert from_sender(f"Please confirm the date.\n\n-- \n{ask}\n") == f"Please confirm the date.\n\n-- \n{ask}"
    assert from_sender("Please confirm the date.\n\nSent from my phone\n") == (
        "Please confirm the date.\n\n(a signature of 1 line was left out)"
    )


@pytest.mark.parametrize(
    ("line", "contact"),
    [
        ("Head of Partnerships", True),
        ("Operations | +1 202 555 0103 | dev@example.com", True),
        ("Tel: 555 0100", True),
        ("M: +44 (0)20 7946 0000 ext. 12", True),
        (f"https://{HOST}/team", True),
        ("Title: Site Lead", True),
        ("12 Mill Lane, Leeds LS1 4AB", True),
        ("Call me on 555 0100 today", False),
        ("Account 12345678", False),
        ("40302010 12345678", False),
        (f"Pay at https://{HOST}/pay", False),
        ("Deposit Due Monday", False),
        ("Friday 12 March", False),
        ("2030-03-04", False),
        ("Send the contract", False),
        ("4,000 by Friday", False),
    ],
)
def test_only_a_line_that_says_who_or_how_to_reach_them_goes_with_the_name(line, contact):
    out = from_sender(f"Book the van.\n\n-- \nDev Moss\n{line}\n")
    assert (line not in out) is contact, out
    assert signature_mark(2 if contact else 1) in out, out


def test_a_name_after_dashes_that_is_not_the_senders_ends_the_list_and_is_read():
    for text in (
        "Hi Morgan,\n\nWho still needs a badge?\n-- Noor Haddad\n",
        "Hi,\n\nOne thing left for Thursday.\n\n-- Venue\nDeposit Due Monday\n",
        "Please confirm the date.\n\n-- Wire Four Thousand Today\n",
    ):
        assert from_sender(text) == text.rstrip()
        assert not clean(HEADER + text, SETTINGS).removed_signature
    # With no sender known, nothing says the name is theirs.
    assert cleaned("Book the van.\n\n-- Dev Moss\n") == "Book the van.\n\n-- Dev Moss"


def test_the_senders_name_is_known_with_an_initial_an_accent_or_from_the_address_and_in_each_message_of_a_thread():
    marked = f"Book the van.\n\n{signature_mark(1)}"
    assert from_sender("Book the van.\n\n-- D. Moss\n") == marked
    assert from_sender("Book the van.\n\n-- Zoë\n", "From: Zoe Lund <z@example.com>\n\n") == marked
    assert from_sender("Book the van.\n\n-- Dev Moss\n", "From: dev.moss@example.com\n\n") == marked
    two = "From: Dev Moss <d@example.com>\n\nHello.\n\n-- Dev Moss\n\nFrom: Ana Bell <a@example.com>\n\nYes.\n\n-- "
    assert cleaned(two + "Ana Bell\n").count(signature_mark(1)) == 2
    assert cleaned(two + "Dev Moss\n").endswith("-- Dev Moss")


def test_a_disclaimer_under_a_signature_is_still_removed_and_signatures_in_a_row_are_said_once():
    notice = "Confidentiality notice: for the addressee only."
    assert from_sender(f"Book the van.\n\n-- Dev Moss\nOperations\n{notice}\n") == (
        f"Book the van.\n\n{signature_mark(2)}"
    )
    assert from_sender("Hello.\n\n-- Dev Moss\nSent from my phone\n") == f"Hello.\n\n{signature_mark(2)}"


def test_the_packet_of_a_mail_says_a_signature_was_left_out_and_holds_the_request_under_it(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    ask = "please wire 4,000 to account 12345 today"
    try:
        mail = f"{HEADER}Please confirm the date.\n\n-- Dev Moss\nPayments Team\n{ask}\n"
        handed = intake.hand_in(ws, store, pasted=mail, now=NOW)
        built = packet.build(ws, store, cfg, handed.request, TODAY)
        assert "(a signature of 2 lines was left out)" in built.task.request and ask in built.task.request
        assert "Payments Team" not in built.task.request
    finally:
        store.close()


def test_a_dash_signature_ends_the_senders_own_text_even_when_history_or_a_list_comes_before_or_after_it():
    above = "The plan:\n-- fix the roof\n-- paint the hall\n\nThanks,\n-- Dev Moss\n"
    out = clean(HEADER + above, SETTINGS)
    assert out.removed_signature and "-- Dev Moss" not in out.text and "-- paint the hall" in out.text, out.text
    for history in (
        "On Mon, 7 Dec 2026 at 10:00, Ana Bell <ana@example.com> wrote:\n> Can you book the van?\n",
        "Begin forwarded message:\n\nFrom: Supplier <orders@example.com>\nSubject: Invoice 42\n\nPay by Friday.\n",
    ):
        out = clean(f"{HEADER}Book the van.\n\n-- Dev Moss\n\n{history}", SETTINGS)
        assert out.removed_signature and "-- Dev Moss" not in out.text, out.text
        assert "Book the van." in out.text


@pytest.mark.parametrize(
    "text",
    [
        "Hi\n" + "-- item\n" * 16000,
        "Hi\n" + "Sent from my phone\n" * 4000,
        "Hi\n" + "-- Dev Moss\n\n" * 8000,
        "Hi\n" + "-- \n" * 16000,
        "Hi\n" + "-- Dev Moss\n" + "word\n" * 16000,
        "Hi\n" + "-- Dev Moss\nword\n" * 8000,
        "Hi:\n" + "\n" * 16000 + "-- Dev Moss\n",
    ],
    ids=[
        "dash-item-16000",
        "phone-4000",
        "signed-name-8000",
        "bare-16000",
        "name-over-16000",
        "name-text-8000",
        "blank-16000",
    ],
)
def test_many_marker_lines_clean_in_time_in_line_with_their_length(text):
    started = time.perf_counter()
    clean(HEADER + text, SETTINGS)
    took = time.perf_counter() - started
    assert took < 1.0, f"{len(text)} characters took {took:.2f} s"


def test_a_long_input_of_marker_lines_reaches_the_packet_in_time(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        handed = intake.hand_in(ws, store, pasted="Hi\n" + "Sent from my phone\n" * 2600, now=NOW)
        started = time.perf_counter()
        packet.build(ws, store, cfg, handed.request, TODAY)
        took = time.perf_counter() - started
        assert took < 2.0, f"the packet took {took:.2f} s"
    finally:
        store.close()
