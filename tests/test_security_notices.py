"""Security notices sorted cautiously (S-1023), from the header alone, in both sorting modes: a notice that asks for an
action, reports a consequential account change or is unclear comes through; only a routine standalone code is set
aside. The senders are fictional (`example.com`)."""

from __future__ import annotations

import pytest

from tests.test_replays_mail_1126 import OTHERS, Answers, Case, item, rows_of, run_one
from tests.test_set_aside import TO_A_LIST, change, sorted_as

SENDER = "no-reply@accounts.example.com"

BROUGHT_THROUGH = [
    "Security alert: confirm this sign-in",
    "Your recovery email was changed",
    "New sign-in to your account",
    "Security notice",
]
SET_ASIDE = ["Use this code to verify your sign-in", "Your one-time code is 482913"]


def a_notice(subject: str) -> Case:
    return Case(
        f"notice-{subject.lower().replace(' ', '-')}",
        SENDER,
        subject,
        ("updates",),
        tuple(OTHERS),
        subject in SET_ASIDE,
    )


# ---- rules-only sorting ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("subject", BROUGHT_THROUGH)
def test_rules_only_sorting_brings_a_security_notice_that_asks_reports_or_is_unclear_through(tmp_path, subject):
    one = {**change(SENDER, bulk=True, categories=["updates"], participants=TO_A_LIST), "title": subject}
    assert sorted_as(tmp_path, one) is None


@pytest.mark.parametrize("subject", SET_ASIDE)
def test_rules_only_sorting_sets_aside_a_routine_standalone_code(tmp_path, subject):
    one = {**change(SENDER, bulk=True, categories=["updates"], participants=TO_A_LIST), "title": subject}
    assert sorted_as(tmp_path, one) == ("notices", "Automated notices")


def test_rules_only_sorting_still_sets_aside_a_routine_notice_with_no_security_wording(tmp_path):
    one = {**change(SENDER, bulk=True, participants=TO_A_LIST), "title": "Build failed on the main branch"}
    assert sorted_as(tmp_path, one) == ("notices", "Automated notices")


def test_the_person_can_change_what_rules_only_sorting_brings_through(tmp_path):
    one = {**change(SENDER, bulk=True, participants=TO_A_LIST), "title": "Security notice"}
    assert sorted_as(tmp_path, one, automated_mail={"keep_words": ["recovery"]}) == ("notices", "Automated notices")


# ---- the stand-in's sorting (the assistant's mode, with no account) -------------------------------------------------


@pytest.mark.parametrize("subject", BROUGHT_THROUGH + SET_ASIDE)
def test_the_stand_in_sorts_the_named_security_examples_as_the_owner_decided(subject):
    case = a_notice(subject)
    _, _, aside = run_one(case)
    assert aside is case.set_aside


# ---- the prompt (the assistant's mode, with an account) --------------------------------------------------------------


def test_the_sorting_packet_states_the_cautious_rule_in_its_stable_part_and_the_headers_in_the_request(tmp_path):
    from engine.ai.adapters.stub import set_responder
    from tests.test_mail_sorting import make, read

    scripted = Answers()
    set_responder(scripted)
    ws, cfg, store = make(tmp_path, [item(a_notice(BROUGHT_THROUGH[0]))])
    try:
        read(ws, store)
        task = scripted.tasks[0]
        assert 'is unclear from its header is "work"' in task.instructions + task.stable
        assert BROUGHT_THROUGH[0] not in task.instructions + task.stable
        assert BROUGHT_THROUGH[0] in task.request
        assert rows_of(task)[0]["subject"] == BROUGHT_THROUGH[0]
    finally:
        store.close()
        set_responder(None)
