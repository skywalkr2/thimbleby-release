"""A receipt for something already paid asks nothing about its due day (S-2868): a message that says it is a receipt, or
that something was paid, makes no deadline, to-do, reminder or question out of the bill's own line, also when the
invoice comes with it; a bill with no word of a payment is still one to pay. Names and numbers are made up."""

from __future__ import annotations

import pytest

from engine import held_ask, receipts
from engine.names import People
from engine.storage import WriteContext
from tests.test_dated_scan import NOW, facts, hand_in
from tests.test_dated_scan import env as env

INVOICE = (
    "Invoice number 7F3A-0042\nDate of issue December 26, 2026\nDate due December 26, 2026\n"
    "Bill to Alex Example\n$21.20 USD due December 26, 2026\nSubtotal $20.00\nAmount due $21.20 USD\n"
)
RECEIPT = (
    "Receipt number 2211-8890\nInvoice number 7F3A-0042\nDate paid December 26, 2026\n"
    "$21.20 paid on December 26, 2026\n"
)
BOTH = (
    "From: Example Hosting <billing@example.com>\nTo: me@example.com\n"
    "Subject: Your receipt from Example Hosting #2211-8890\n\n"
    f"Thanks for your business.\n\nAttached file: invoice.pdf\n{INVOICE}\nAttached file: receipt.pdf\n{RECEIPT}"
)
LINE = "$21.20 USD due December 26, 2026"


def outcomes(store, cs_id):
    return store.read().get("changeset", cs_id).data["ops"]


@pytest.mark.parametrize(
    "text",
    [
        BOTH,
        f"{INVOICE}\nThank you for your payment.",
        f"{INVOICE}\nThis invoice was paid with the card ending in 0000.",
        "Payment received. Due 2026-12-26.",
        f"{INVOICE}\n{RECEIPT}\nBalance due $0.00",
    ],
)
def test_a_message_that_says_it_is_paid_asks_nothing_about_a_day(env, text):
    ws, cfg, store = env
    cs_id, _ = hand_in(ws, cfg, store, text)
    assert outcomes(store, cs_id) == [] and facts(store) == []


@pytest.mark.parametrize(
    "text",
    [
        INVOICE,
        f"{INVOICE}\nA receipt follows once it is paid.",
        f"{INVOICE}\nPayment is due on receipt of this invoice.",
        f"{INVOICE}\nThis invoice was not paid.",
        f"{INVOICE}\n$0.00 paid on December 1, 2026",
        f"{INVOICE}\n$10.00 was paid. Remaining balance $11.20.",
        f"{INVOICE}\nYour last invoice was paid. This one is overdue.",
    ],
)
def test_a_bill_with_no_word_that_all_of_it_is_paid_is_still_one_to_pay(env, text):
    ws, cfg, store = env
    cs_id, _ = hand_in(ws, cfg, store, text)
    assert [o["op"]["on"] for o in outcomes(store, cs_id)] == ["2026-12-26"]


def test_another_deadline_in_a_message_that_says_something_was_paid_is_still_asked_about(env):
    ws, cfg, store = env
    text = "The printer's invoice was paid. The signed form is due 2026-12-30. Upload your receipt by 2026-12-29."
    cs_id, _ = hand_in(ws, cfg, store, text)
    assert [o["op"]["on"] for o in outcomes(store, cs_id)] == ["2026-12-30"]
    assert receipts.read(cfg, "Expenses", "Upload your receipt by 2026-12-29. The form is due 2026-12-30.") is None


DUE = "due December 26, 2026."


@pytest.mark.parametrize(
    "text",
    [
        f"Invoice A was paid. Invoice B: $90 {DUE}",
        f"Invoice A was paid.\nInvoice B\nAmount $90\nPayment is {DUE}",
        f"Payment received for invoice 11, $90. Invoice 12, $90, is {DUE}",
        f"Payment received for a deposit of $10. The other $90 is {DUE}",
        f"Payment received: $10. Invoice total $100. Payment is {DUE}",
        f"Thank you for your payment of $50.00. Your bill of $90.00 is {DUE}",
        f"Payment received. Your next payment of $90 is {DUE}",
        f"Payment received. Another payment of $90 is {DUE}",
        f"Your last payment was received, thank you for your payment last month. $90 {DUE}",
        f"Payment received.\n$20 {DUE}\n$90 {DUE}",
        f"Payment received. The $90 grant application is {DUE}",
        f"You paid $90 for the workshop. The $90 grant application is {DUE}",
        f"Payment received. The invoice for the printer is {DUE}",
        f"Payment received. The amount of paper to order is {DUE}",
        f"Thank you for your payment. The signed payment form is {DUE}",
        f"Payment received for the application fee. The application is {DUE}",
        f"Payment received for the entry fee. The entry is {DUE}",
        f"You paid $90 for the application. The $90 application is {DUE}",
        f"Invoice 17 was paid, but invoice 18 is {DUE}",
        f"Invoice A was paid, but invoice B for $90 is {DUE}",
        f"You paid $25 toward the $100 total. $100 {DUE}",
        f"Payment received: USD 60. EUR 60 {DUE}",
        f"Payment received: $60. €60 {DUE}",
        f"Invoice 17 was paid, but invoice 18 is open. Invoice 18 is {DUE}",
        f"Invoice 17 was paid and invoice 18 is still open. Payment is {DUE}",
        f"Invoice 17 was paid, invoice 18 isn't. Payment is {DUE}",
        f"Invoice 17 was paid. The other one is open. Payment is {DUE}",
        f"Invoice 17 was paid. 18 is {DUE}",
        f"Payment received for your $50 entry fee. The due date for your $50 entry is {DUE[4:]}",
        f"You paid $100 for the application fee. The $100 application due date is {DUE[4:]}",
    ],
)
def test_what_is_not_shown_to_be_the_paid_bill_keeps_its_day(env, text):
    """Another bill, a rest, a later payment and a deadline that only names money are asked about (A21, A22)."""
    ws, cfg, store = env
    cs_id, _ = hand_in(ws, cfg, store, text)
    assert "2026-12-26" in [o["op"].get("on") for o in outcomes(store, cs_id)]


@pytest.mark.parametrize(
    "text",
    [
        f"Your receipt from Example Hosting. You paid $21.20. Your Example Hosting bill of $21.20 was {DUE}",
        f"Payment received for invoice 12. Invoice 12 is {DUE}",
        f"Payment received: $60. 60 USD {DUE}",
        f"Invoice 17 and invoice 18 were paid. Invoice 18 was {DUE}",
        f"You paid $21.20. Due date for the bill of $21.20: {DUE[4:]}",
        f"Payment received: $1,200.00 for invoice 12.\nInvoice 12: $1,200 {DUE}",
        f"Invoice 12\nTotal USD 90.00\nPayment {DUE}\nPaid in full.",
    ],
)
def test_the_line_of_the_paid_bill_asks_nothing_however_it_is_written(env, text):
    ws, cfg, store = env
    cs_id, _ = hand_in(ws, cfg, store, text)
    assert outcomes(store, cs_id) == [] and facts(store) == []


@pytest.mark.parametrize(
    "line",
    [
        "Submit the $90 grant application by December 26, 2026.",
        "Invoice B: $90 due December 26, 2026.",
        "Your next payment of $90 is due December 26, 2026.",
    ],
)
def test_a_to_do_that_is_not_the_paid_bill_stays(env, line):
    ws, cfg, store = env
    todo = {"op": "action.add", "text": line, "owners": [cfg.workspace.user.person], "due": "2026-12-26"}
    cs_id, _ = hand_in(ws, cfg, store, f"Invoice A was paid. {line}", [{**todo, "evidence": {"quote": line}}])
    assert ("action.add", "2026-12-26") in [(o["op"]["op"], o["op"].get("due")) for o in outcomes(store, cs_id)]


def test_what_the_assistant_reads_from_a_paid_bill_keeps_its_words_and_no_day(env):
    ws, cfg, store = env
    text = BOTH + "Your next payment of $21.20 is due January 26, 2027.\n"
    paid = "Example Hosting was paid $21.20 for invoice 7F3A-0042"
    later = "The next payment to Example Hosting is $21.20"
    next_line = "Your next payment of $21.20 is due January 26, 2027."
    ops = [
        {"op": "fact", "text": paid, "evidence": {"quote": LINE}, "on": "2026-12-26", "on_kind": "bill"},
        {"op": "fact", "text": later, "evidence": {"quote": next_line}, "on": "2027-01-26", "on_kind": "bill"},
        {
            "op": "action.add",
            "text": "Pay Example Hosting invoice 7F3A-0042",
            "owners": [cfg.workspace.user.person],
            "due": "2026-12-26",
            "evidence": {"quote": LINE},
        },
    ]
    before = {a.id for a in store.read().list("action")}
    cs_id, source = hand_in(ws, cfg, store, text, ops)
    made = {f.data["text"]: f.data for f in store.read().list("fact") if f.data.get("source") == source}
    # The receipt, its amount and its number are still there to find; only the paid day is gone.
    assert made[paid].get("on") is None and made[paid].get("remind_at") is None
    assert str(made[later]["on"]) == "2027-01-26"
    assert {a.id for a in store.read().list("action")} == before
    reminders = [o["op"] for o in outcomes(store, cs_id) if o["op"]["op"] == "record.set"]
    assert [r["evidence"]["quote"] for r in reminders] == [next_line]
    # The same steps on the invoice alone stand: nothing says it is paid.
    cs_id, _ = hand_in(ws, cfg, store, INVOICE, ops[:1] + ops[2:])
    assert [o["op"].get("on") or o["op"].get("due") for o in outcomes(store, cs_id)][:2] == ["2026-12-26"] * 2


def test_the_question_about_a_day_says_what_is_due_and_to_whom(env):
    ws, cfg, store = env
    cs_id, source = hand_in(ws, cfg, store, LINE)
    (found,) = outcomes(store, cs_id)
    request = next(r.id for r in store.read().list("request") if r.data.get("source") == source)
    with store.transaction() as tx:
        ctx = WriteContext(actor="pm", trust="trusted", op="test.receipts")
        kept = tx.get("source", source)
        watched = {"source": "mail", "key": "m1"}
        titled = {"title": "Invoice for December", "watched": {**watched, "change": "new"}}
        tx.update("source", source, titled, ctx, read_version=kept.version)
        tx.create(
            "snapshot",
            {
                **watched,
                "content_hash": "0" * 64,
                "seen_at": NOW.isoformat(),
                "title": "Invoice for December",
                "message": {"sender": "Example Hosting <billing@example.com>"},
            },
            ctx,
        )
    asked = held_ask.of_outcome(store.read(), People(store, cfg), found, cfg=cfg, request=request)
    assert (asked["ask"], asked["value"]) == ("fact_date", "2026-12-26")
    assert (asked["amount"], asked["from_name"]) == ("$21.20 USD", "Example Hosting")
    assert asked["from_title"] == "Invoice for December" and asked["quote"] == LINE


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("$21.20 USD due", ["$21.20 USD"]),
        ("€1,200.00 or US$5", ["€1,200.00", "US$5"]),
        ("40.00 AUD and AUD 7", ["40.00 AUD", "AUD 7"]),
        ("Room 1200 on 2026-12-01", []),
    ],
)
def test_an_amount_is_a_number_with_a_currency(text, found):
    assert receipts.amounts(text) == found


def test_a_to_do_for_the_invoice_that_is_still_open_stays(env):
    ws, cfg, store = env
    line = f"Invoice 18 is {DUE}"
    todo = {"op": "action.add", "text": "Pay invoice 18", "owners": [cfg.workspace.user.person]}
    todo |= {"due": "2026-12-26", "evidence": {"quote": line}}
    cs_id, _ = hand_in(ws, cfg, store, f"Invoice 17 was paid, but invoice 18 is open. {line}", [todo])
    assert "action.add" in [o["op"]["op"] for o in outcomes(store, cs_id)]


def test_a_to_do_for_what_a_fee_was_paid_for_stays(env):
    """Paying to apply isn't applying (A22)."""
    ws, cfg, store = env
    line = f"The application is {DUE}"
    todo = {"op": "action.add", "text": "Send the application", "owners": [cfg.workspace.user.person]}
    todo |= {"due": "2026-12-26", "evidence": {"quote": line}}
    cs_id, _ = hand_in(ws, cfg, store, f"Payment received for the application fee. {line}", [todo])
    assert "action.add" in [o["op"]["op"] for o in outcomes(store, cs_id)]
