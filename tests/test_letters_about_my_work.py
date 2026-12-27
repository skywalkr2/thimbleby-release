"""A message somebody wrote to the person alone about their own work is never set aside (S-2805)."""

from __future__ import annotations

import json

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.mail_project import project_names
from engine.mail_sorting import Header, build_task
from engine.triage import classify_placed
from engine.watch import refresh
from tests import test_mail_project as shared
from tests.test_mail_project import BOOK
from tests.test_own_mailboxes import INBOX
from tests.test_sides import BUSINESS_ID, PERSONAL_ID

mail = shared.mail

OFFER = f"I read {BOOK} and would like to narrate it. Would you like a sample?"
STRANGER = "Osric Pell <osric@example.com>"


def change(words=OFFER, *, title="A thought", sender=STRANGER, **message):
    text = f"From: {sender}\nTo: me@example.com\nSubject: {title}\n\n{words}"
    said = {"sender": sender, "participants": [], "categories": [], **message}
    base = {"source": INBOX, "key": "n", "change": "new", "before": "", "added": [], "removed": []}
    return {**base, "title": title, "author": sender, "now": text, "our_accounts": [], "message": said}


def kept(mail, facts) -> bool:
    closed, stays, _ = classify_placed(mail.store, mail.cfg, facts)
    return closed is None and stays


@pytest.mark.parametrize(
    "facts",
    [
        change(),
        change("Would you like a sample?", title=f"An audiobook of {BOOK}"),
        change(categories=["promotions"]),
    ],
    ids=["in the letter", "in the subject", "filed under promotions by the mail service"],
)
def test_a_letter_that_names_my_book_stays_with_me(mail, facts):
    assert kept(mail, facts)


def test_a_book_whose_title_is_two_everyday_words_is_still_my_work(mail):
    with mail.store.transaction() as tx:
        tx.create("project", {"name": "First Light", "parent": BUSINESS_ID}, shared.PM)
    assert kept(mail, change("Would you like a sample?", title="An audiobook of First Light"))


@pytest.mark.parametrize(
    "facts",
    [
        change("Would you like a sample?"),
        change(bulk=True),
        change(automatic="generated"),
        change(participants=["a@example.com", "b@example.com"]),
        change(sender="Offers <no-reply@example.com>"),
        change(sender_verified=False),
        change(f"This is a personal letter.\n\n> {OFFER}"),
        change(f"See below.\n\n---------- Forwarded message ---------\nFrom: Ana <ana@example.com>\n\n{OFFER}"),
        change(f"See the file.\n\nAttached file: offer.pdf\n{OFFER}"),
    ],
    ids=["no name", "a mailing", "automatic", "to several", "an address that sends by itself", "forged"]
    + ["quoted", "forwarded", "attached"],
)
def test_a_mailing_or_a_name_that_is_not_the_writers_own_is_sorted_as_before(mail, facts):
    assert not kept(mail, facts)


def test_my_own_rule_about_the_sender_comes_first(mail):
    rule = {
        "name": "Not him",
        "kind": "sender-rule",
        "params": {"senders": ["osric@example.com"]},
        "set_aside": "sales",
    }
    mail.cfg.watch.triage.append(type(mail.cfg.watch).model_validate({"version": 1, "triage": [rule]}).triage[0])
    closed, stays, _ = classify_placed(mail.store, mail.cfg, change())
    assert closed["section"] == "sales" and not stays


def test_the_letter_is_handed_in_and_a_mailing_that_names_the_book_is_set_aside_by_the_sorting(mail):
    """The path of the person's own mailbox: the assistant would call both sales."""
    mail.cfg.watch.sorting = "ai"
    letter = mail.row("letter", STRANGER, OFFER, title="A thought", received=mail.at)
    mailing = mail.row("mailing", "Deals <deals@example.com>", "Buy now", title=f"Like {BOOK}?", received=mail.at)
    mail.held["home"] += [letter, {**mailing, "people": ["a@example.com", "b@example.com"]}]
    mail.save()

    def respond(task):
        rows = [json.loads(line) for line in task.request.splitlines() if line.startswith("{")]
        return json.dumps({"answers": [{"id": r["id"], "answer": "sales", "kind": "none"} for r in rows]})

    set_responder(respond)
    try:
        refresh(mail.ws, mail.store, mail.cfg, INBOX, mail.at, router=Router(mail.cfg, mail.store, env={}))
    finally:
        set_responder(None)
    saved = {s.data["key"]: s.data.get("set_aside") for s in mail.store.read().list("snapshot")}
    assert saved["letter"] is None and saved["mailing"]["section"] == "sales"


def test_the_sorting_is_told_my_projects_of_the_sides_this_mailbox_serves(mail):
    view = mail.store.read()
    assert BOOK in project_names(view, mail.cfg, frozenset({PERSONAL_ID}))
    assert project_names(view, mail.cfg, None) == []
    task, _ = build_task(
        mail.ws, mail.cfg, [Header("n", STRANGER, "A thought", (), None, (), None)], view, frozenset({BUSINESS_ID})
    )
    assert f"- {BOOK}" in task.stable and "only the names" not in task.request


def test_a_jobs_mailbox_is_told_only_the_jobs_own_projects(mail):
    """Nothing of the person's own life or business reaches the sorting of a job's mail."""
    settings = mail.cfg.workspace.model_dump()
    settings["project"]["sides"] = [{"project": BUSINESS_ID, "kind": "job"}]
    mail.cfg.workspace = type(mail.cfg.workspace).model_validate(settings)
    view = mail.store.read()
    with_the_jobs = project_names(view, mail.cfg, frozenset({BUSINESS_ID}))
    assert BOOK in with_the_jobs, "the project stands on that side"
    assert BOOK not in project_names(view, mail.cfg, frozenset({PERSONAL_ID}))
    assert not set(with_the_jobs) & set(project_names(view, mail.cfg, frozenset({PERSONAL_ID})))
