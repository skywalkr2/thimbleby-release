"""Why something couldn't be added, for the person (design 6.7, 7.7): every check that can refuse a step has a reason in
the wording sheet, and Today's row and the change's card carry it, never the words written for the assistant. Names and
texts are made up or come from the fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine import not_added
from engine.applier import REFUSED_WITH, STEP_FAILED
from engine.dispatcher import SUPERSEDED
from engine.invariants import load
from tests.test_review_batches import batch, finish, with_changeset
from tests.test_review_lines import env, review_batches, reviews  # noqa: F401

WORDS = json.loads((Path(__file__).parent.parent / "web/src/wording/en.json").read_text(encoding="utf-8"))


def refused(*checks: str, reason: str = "words for the assistant") -> dict:
    problems = [{"check": c, "severity": "refuse", "message": reason} for c in checks]
    return {"status": "refused", "reason": reason, "problems": problems}


def test_every_check_that_can_refuse_a_step_has_a_reason_the_screen_can_say():
    assert set(load()) <= set(not_added.WHY)
    for reason in not_added.REASONS:
        said = WORDS[f"queue.not_added.{reason}"]
        assert said.endswith(".") and "{" not in said, reason
    assert {k for k in WORDS if k.startswith("queue.not_added.")} == {f"queue.not_added.{r}" for r in not_added.REASONS}


@pytest.mark.parametrize(
    ("outcome", "why", "said"),
    [
        (refused("reply-not-owed"), "reply", None),
        (refused("reply-settled"), "settled", None),
        (refused("evidence", "targets"), "words", None),
        (refused("a-check-from-later"), "other", None),
        ({"status": "refused", "reason": f"{REFUSED_WITH}ACT-7 is gone", "problems": []}, "together", None),
        ({"status": "refused", "reason": f"{STEP_FAILED} (KeyError)", "problems": []}, "failed", None),
        ({"status": "refused", "reason": SUPERSEDED, "problems": []}, "said", SUPERSEDED),
        ({"status": "refused", "reason": None, "problems": []}, "other", None),
    ],
)
def test_a_refusal_is_said_in_the_screens_words_or_the_apps_own_sentence(outcome, why, said):
    assert not_added.why(outcome) == {"why": why, "said": said}


def test_only_a_refused_step_has_a_reason():
    assert not_added.why({"status": "applied", "problems": []}) is None
    assert not_added.why({"status": "held", "reason": "Yours to say", "problems": []}) is None


def test_todays_row_for_what_could_not_be_added_carries_why(env):  # noqa: F811
    store = env[2]
    first, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("action.add", "refused")])
    found = store.read().get("changeset", cs_id)
    ops = [{**o, **refused("evidence"), "op": {**o["op"], "text": "Pay the hall"}} for o in found.data["ops"]]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    [line] = reviews(env)
    assert [i["not_added"] for i in line["items"]] == [{"why": "words", "said": None}]
