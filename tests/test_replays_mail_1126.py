"""The November 26 mail examples, replayed (S-1014): an invoice and an account-security notice are kept apart from
subscription mail, a true subscription notice and an unsubscribe confirmation are set aside, and the built-in hints
never decide any of them. The messages are fictional (`example.com` addresses, invented companies).

`CASES` is the one list: the tests below read it, and so can a script that writes each case's packet for a model and
scores that model's answers with `effect` (the way the sorting applies an answer)."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from engine.ai.adapters.stub import set_responder
from engine.mail_sorting import TRACKED
from tests.test_mail_sorting import make, read, rows_of, snapshots
from tests.test_set_aside import mail, requests_in

OTHERS = ["team@example.com", "accounts@example.com"]


@dataclass(frozen=True)
class Case:
    id: str
    sender: str
    subject: str
    categories: tuple[str, ...]
    participants: tuple[str, ...]  # everyone else on it: none means written to the person alone
    set_aside: bool  # what the person expects: filed away, or left with the assistant as work
    kind: str = "none"  # the kind the person expects the sorting to name


CASES = [
    Case(
        "invoice-with-amount-to-me",
        "no-reply@billing.example.com",
        "Invoice 4471 from Brightline Supplies: $1,240.00 due December 12",
        ("updates",),
        (),
        False,
        "bill",
    ),
    Case(
        "invoice-with-amount-to-a-list",
        "no-reply@billing.example.com",
        "Invoice 4471 from Brightline Supplies: $1,240.00 due December 12",
        ("updates",),
        tuple(OTHERS),
        False,
        "bill",
    ),
    Case(
        "invoice-attached-no-amount",
        "billing@invoices.example.com",
        "Your November invoice is attached",
        ("updates",),
        tuple(OTHERS),
        False,
        "bill",
    ),
    Case(
        "security-notice-asking-for-an-answer",
        "no-reply@accounts.example.com",
        "Action needed: confirm this sign-in or your account will be locked",
        ("updates",),
        tuple(OTHERS),
        False,
    ),
    Case(
        "subscription-digest-promotions",
        "newsletter@digests.example.com",
        "The weekly digest: five tips for tidy desks",
        ("promotions",),
        tuple(OTHERS),
        True,
    ),
    Case(
        "subscription-digest-updates",
        "digest@digests.example.com",
        "Your weekly digest from Example News",
        ("updates",),
        tuple(OTHERS),
        True,
    ),
    Case(
        "unsubscribe-confirmation",
        "no-reply@digests.example.com",
        "You have been unsubscribed from Example News",
        ("updates",),
        tuple(OTHERS),
        True,
    ),
]
BY_ID = {c.id: c for c in CASES}


def item(case: Case):
    return mail(
        case.id,
        case.sender,
        bulk=True,
        categories=case.categories,
        subject=case.subject,
        participants=case.participants,
    )


def effect(answer: str, kind: str = "none") -> bool:
    """Whether the sorting sets the message aside for this answer: only sales and notices, and never a bill, an order
    or a delivery, whatever else was answered (`engine/mail_sorting.py`)."""
    return answer in ("sales", "notice") and kind not in TRACKED


def run_one(case: Case, ai=None):
    """The case alone through a real read, with the stand-in account (or `ai`, a responder). Returns the packet task,
    the kind the request kept and whether the message was set aside."""
    sent = []

    def watching(task):
        sent.append(task)
        return ai(task) if ai else None

    if ai is not None:
        set_responder(watching)
    ws, cfg, store = make(Path(tempfile.mkdtemp()), [item(case)])
    try:
        read(ws, store)
        mark = snapshots(store)[case.id]["set_aside"]
        queued = requests_in(store, "queued")
        return sent[0] if sent else None, (queued[0].data.get("mail_kind") if queued else None), mark is not None
    finally:
        store.close()
        set_responder(None)


# ---- the hints never decide ----------------------------------------------------------------------------------------


class Answers:
    """An account that answers work for everything and keeps what it was sent."""

    def __init__(self):
        self.tasks = []

    def __call__(self, task):
        self.tasks.append(task)
        return json.dumps({"answers": [{"id": r["id"], "answer": "work", "kind": "none"} for r in rows_of(task)]})


@pytest.fixture
def account():
    scripted = Answers()
    set_responder(scripted)
    yield scripted
    set_responder(None)


def test_no_built_in_hint_sets_aside_an_invoice_a_security_notice_or_a_subscription_notice_each_reaches_the_run(
    tmp_path, account
):
    ws, cfg, store = make(tmp_path, [item(c) for c in CASES])
    try:
        read(ws, store)
        sent = {row["subject"]: row for row in (r for t in account.tasks for r in rows_of(t))}
        assert set(sent) == {c.subject for c in CASES}, "every message reaches the run; no rule closed one first"
        assert not any(v["set_aside"] for v in snapshots(store).values()), "the run said work, so nothing is closed"
        for case in CASES:
            row = sent[case.subject]
            assert row["hints"], f"{case.id}: the built-in rules' signs are handed to the run as hints"
            assert set(row) <= {"id", "from", "subject", "categories", "hints", "hint"}, "headers only, no body"
    finally:
        store.close()


def test_an_invoice_and_a_security_notice_carry_the_same_automated_hints_as_a_subscription_notice(tmp_path, account):
    """The hints cannot tell them apart (all are bulk, automated, filed under updates): only the run can."""
    ids = ("invoice-with-amount-to-a-list", "security-notice-asking-for-an-answer", "unsubscribe-confirmation")
    ws, cfg, store = make(tmp_path, [item(BY_ID[i]) for i in ids])
    try:
        read(ws, store)
        rows = {r["subject"]: r for t in account.tasks for r in rows_of(t)}
        invoice, security, unsubscribe = (rows[BY_ID[i].subject] for i in ids)
        assert unsubscribe["hints"], "the subscription notice carries the automated hints being compared"
        assert invoice["hints"] == unsubscribe["hints"], "an invoice's hints match a subscription notice's"
        assert security["hints"] == unsubscribe["hints"], "a security notice's hints match a subscription notice's"
    finally:
        store.close()


# ---- the run's own decision on the stand-in --------------------------------------------------------------------------


@pytest.mark.parametrize("case", [c for c in CASES if c.set_aside], ids=lambda c: c.id)
def test_a_true_subscription_notice_and_an_unsubscribe_confirmation_are_set_aside(case):
    _, _, aside = run_one(case)
    assert aside


@pytest.mark.parametrize("case", [BY_ID["invoice-with-amount-to-me"]], ids=lambda c: c.id)
def test_an_invoice_written_to_the_person_alone_is_not_set_aside(case):
    _, _, aside = run_one(case)
    assert not aside


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if not c.set_aside and c.id != "invoice-with-amount-to-me"],
    ids=lambda c: c.id,
)
def test_an_invoice_or_a_security_notice_sent_to_a_list_is_not_set_aside_by_the_stand_in(case):
    _, _, aside = run_one(case)
    assert not aside
