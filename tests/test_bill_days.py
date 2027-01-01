"""A card's or a service's statement that only says it is ready gives a to-do with the day the same bill had last time
(S-2997), whoever gave it then, and never another card's."""

from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine

from engine import learning_effects
from engine.applier import apply_as_person
from engine.bill_days import next_on
from tests.test_answers_to_my_mail import ME, Box
from tests.test_set_aside import NOW

BANK = "cards@harborbank.example.com"
FIRST = datetime(2026, 11, 2, 15, tzinfo=UTC)
READY = "Your statement for the {} is ready. Sign in to see it."


def statement(box, name, card, *, days, body=None, sender=BANK, text=None, read=None):
    """A card's statement that arrives some days after the first one, read into one to-do; its id and fields."""
    later = FIRST + timedelta(days=days)
    with time_machine.travel(later, tick=True):
        box.now = later
        body = body or READY.format(card)
        box.puts("inbox", name, sender, f"Your {card} statement", body, (NOW - later) / timedelta(hours=1) + 1)
        if read is not None:
            box.items["inbox"][-1]["text"] = read
            box.write()
        due = {"due_words": "November 12, 2026", "due": "2026-11-12"} if "November 12" in body else {}
        step = {"op": "action.add", "text": text or f"Pay the {card}", "owners": [box.me], **due}
        box.read("inbox", {**step, "evidence": {"quote": body.split(".")[0]}})
    made = [a for a in box.store.read().list("action") if a.data["text"] == step["text"]]
    return made[-1].id, made[-1].data


def gives(box, action, day):
    version = box.store.read().get("action", action).version
    change = {"op": "record.edit", "record": {"kind": "action", "id": action}, "fields": {"due": day}}
    apply_as_person(box.store, box.cfg, [{**change, "read_version": version}], "Changed", all_or_nothing=True)


def test_the_day_the_person_gave_is_kept_for_the_cards_next_statement_and_no_other_cards(tmp_path):
    box = Box(tmp_path)
    first, data = statement(box, "nov", "Harbor Bank card", days=0)
    assert data["due"] is None  # nothing says it yet: Today asks for it
    gives(box, first, "2026-11-12")
    _, next_month = statement(box, "dec", "Harbor Bank card", days=30, text="Pay the Harbor Bank December card")
    assert (next_month["due"], next_month["due_check"]) == ("2026-12-12", True)
    _, other = statement(box, "travel", "Harbor Bank travel card", days=31)
    assert other["due"] is None
    _, stranger = statement(
        box,
        "else",
        "Harbor Bank Card",
        days=32,
        sender="billing@lanternstore.example.org",
        text="Pay the Harbor bank card",
    )
    assert stranger["due"] is None


def test_the_day_a_message_gave_is_used_too_and_a_second_notice_for_the_same_month_gives_none(tmp_path):
    box = Box(tmp_path)
    said = "The Harbor Bank card payment is due November 12, 2026. The amount to pay is $64.20."
    _, data = statement(box, "nov", "Harbor Bank card", days=0, body=said, text="Pay the Harbor Bank card, $64.20")
    assert (data["due"], data["due_check"]) == ("2026-11-12", False)
    _, again = statement(box, "reminder", "Harbor Bank card", days=2)
    assert again["due"] is None
    _, later = statement(box, "dec", "Harbor Bank card", days=32, text="Pay the Harbor Bank card.")
    assert later["due"] == "2026-12-12"


@pytest.mark.parametrize(
    ("day", "today", "found"),
    [(12, "2026-11-12", "2026-11-12"), (12, "2026-12-13", "2027-01-12"), (31, "2027-02-01", "2027-02-28")],
)
def test_the_next_date_on_a_day_of_the_month(day, today, found):
    assert next_on(day, date.fromisoformat(today)) == date.fromisoformat(found)


@pytest.mark.parametrize(
    ("words", "asks"),
    [
        ("When a statement or notice shows a card is paid by automatic payment, make a to-do with its day.", False),
        ("When a card statement comes, make a to-do to pay it with its due day.", False),
        ("Put the day each bill is taken on the schedule.", False),
        ("Pay the Harbor Bank card from the joint account every month.", True),
        ("Send Ana the statement each month.", True),
    ],
)
def test_a_wish_to_track_a_kind_of_mail_is_never_asked_about_and_one_that_pays_or_sends_is(words, asks):
    assert learning_effects.needs_yes("lesson", {"text": words}, corrected=True, own=True) is asks


def test_a_bill_whose_day_is_to_be_checked_stands_on_the_schedule_and_is_asked_about_on_today(tmp_path):
    """It was on nothing: no day on the schedule, no line on Today and never overdue."""
    from engine.open_items import open_actions
    from engine.schedule import schedule
    from engine.today_queue import queue

    box = Box(tmp_path)
    paid, _ = statement(box, "nov", "Harbor Bank card", days=0)
    gives(box, paid, "2026-11-12")
    bill, data = statement(box, "dec", "Harbor Bank card", days=30, text="Pay the Harbor Bank December card")
    assert (data["due"], data["due_check"]) == ("2026-12-12", True)
    for day in (2, 11, 12, 15):
        now = datetime(2026, 12, day, 15, tzinfo=UTC)
        with time_machine.travel(now, tick=True):
            [on] = schedule(box.store, box.cfg, now, date(2026, 12, 12), 1)
            assert [(e.action, e.state) for e in on.all_day if e.action == bill] == [(bill, "to_check")]
            [line] = [x for x in queue(box.ws, box.store, box.cfg, now) if bill in x.actions]
            assert (line.kind, line.state, line.due) == ("needs_date", "to_check", "2026-12-12")
            late = [r.id for r in open_actions(box.store, box.cfg, now.date(), now=now) if r.state == "overdue"]
            assert bill not in late


@pytest.mark.parametrize(
    "body",
    [
        "Your statement is ready. The payment due date is December 20, 2026.",
        "Your statement is ready. Please pay by December 20.",
    ],
)
def test_a_statement_that_states_its_own_day_never_gets_last_months(tmp_path, body):
    box = Box(tmp_path)
    first, _ = statement(box, "nov", "Harbor Bank card", days=0)
    gives(box, first, "2026-11-12")
    _, data = statement(box, "dec", "Harbor Bank card", days=30, body=body, text="Pay the Harbor Bank December card")
    assert data["due"] is None


def test_other_work_that_comes_again_from_one_sender_takes_no_day_from_the_last_time(tmp_path):
    box = Box(tmp_path)
    first, _ = statement(box, "nov", "timesheets", days=0, text="Approve the timesheets")
    gives(box, first, "2026-11-12")
    _, data = statement(box, "again", "timesheets", days=14, text="Approve the timesheets.")
    assert data["due"] is None


@pytest.mark.parametrize(
    ("sent", "body"),
    [
        ("Wed, 02 Dec 2026 14:20:00 +0000", "Your statement is ready. Sign in to see it."),
        # Written in the sender's own zone, the day it was sent can be tomorrow's here.
        ("Thu, 03 Dec 2026 04:20:00 +0900", "Your statement is ready. Sign in to see it."),
        ("Tue, 01 Dec 2026 14:20:00 +0000", "Your statement is ready. Statement date: December 2, 2026"),
    ],
)
def test_the_day_a_mail_was_sent_or_its_statement_made_is_not_the_day_to_pay(tmp_path, sent, body):
    """The text is the one the mail reader itself writes, with the message's own Date line."""
    from engine.connectors.mailbox import message_item

    box = Box(tmp_path)
    first, _ = statement(box, "nov", "Harbor Bank card", days=0)
    gives(box, first, "2026-11-12")
    raw = f"From: Harbor Bank <{BANK}>\r\nTo: {ME}\r\nDate: {sent}\r\nMessage-ID: <dec@harborbank.example.com>\r\n"
    read = message_item(f"{raw}Subject: Your Harbor Bank card statement\r\n\r\n{body}\r\n".encode()).text
    assert f"Date: {sent}" in read
    bill = "Pay the Harbor Bank December card"
    _, data = statement(box, "dec", "Harbor Bank card", days=30, body=body, text=bill, read=read)
    assert (data["due"], data["due_check"]) == ("2026-12-12", True)


def test_only_a_payment_with_no_day_reads_the_earlier_to_dos(workspace):
    """Every to-do added asks this, and a year's to-dos take a good part of a second to read."""
    from types import SimpleNamespace

    from engine.bill_days import dated

    cfg = workspace.config(env={})
    read = []
    view = SimpleNamespace(shared_list=lambda kind: read.append(kind) or [])

    def add(text, due=None):
        return SimpleNamespace(op="action.add", text=text, due=due, due_words=None, waiting_for=None, reply_owed=None)

    assert dated(view, cfg, [add("Check the proof"), add("Pay the card bill", "2026-10-09")]) is None and read == []
    assert dated(view, cfg, [add("Check the proof"), add("Pay the card bill")]) == [] and read == ["action"]
