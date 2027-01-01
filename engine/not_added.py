"""Why something the assistant found couldn't be added, for the person (design 6.7, 7.7). A refusal is written for the
assistant, so that it can mend its answer; the person reads the reason under it in the screen's own words. `WHY` names,
for every check that can refuse a step, the reason the screen says (`queue.not_added.<reason>` in the wording sheet)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine.reply_lines import QUOTED_BELOW

#: The check named on a step whose write was refused as it was saved.
NOT_SAVED = "not-saved"
#: The reason for a check named nowhere here, such as a check on the wording that the person set to refuse.
OTHER = "other"
#: The outcome's own words are the reason: the app wrote them for the person when it closed the step.
SAID = "said"

WHY = {
    "act-approval": "only_you",
    "act-content": "incomplete",
    "act-from-outside": "only_you",
    "act-offer-recipient": "reader",
    "act-publisher-only": "only_you",
    "act-recipient": "reader",
    "act-reminder": "only_you",
    "act-week": "only_you",
    "allowed-ops": "not_here",
    "asked-by-mail": "asked",
    "audience": "audience",
    "conflict-sides": "words",
    "cross-side": "side",
    "discarded-routing": "said_no",
    "draft-offer": "reader",
    "evidence": "words",
    "follow-on-reach": "too_far",
    "found-words": "words",
    "from-deleted-mail": "deleted",
    "guess-fit-reach": "too_far",
    "id-in-title": "wording",
    "inferred-fact": "guessed",
    "learning-evidence": "words",
    "learning-question": "lesson",
    "learning-reach": "lesson",
    "max-ops": "too_much",
    "miss-left-unlearned": "lesson",
    "names-assistant": "wording",
    "never-shown": "wording",
    "new-reference": "gone",
    "one-owner": "one_owner",
    "outside-reword": "only_you",
    "outside-routing": "only_you",
    "paused": "paused",
    "person-only": "only_you",
    "plugin-validator": "addon",
    "put-off-question": "later",
    "question-asked-before": "asked_before",
    "question-links": "link",
    "record-changed": "gone",
    "reply-not-owed": "reply",
    "reply-settled": "settled",
    "required-ops": "incomplete",
    "rule-not-report": "rule",
    "said-not-to": "left_as_is",
    "single-value": "lesson",
    "still-referred-to": "in_use",
    "targets": "gone",
    NOT_SAVED: "saving",
    QUOTED_BELOW: "quoted",
}
#: Every reason the screen has words for.
REASONS = (*sorted({*WHY.values()}), "together", "failed", OTHER)


def why(outcome: Mapping[str, Any]) -> dict[str, str | None] | None:
    """Why a refused step wasn't done, for the screen: the `why` it has words for, or `said` with the outcome's own
    sentence when the app wrote it for the person. None for a step that wasn't refused."""
    if outcome.get("status") != "refused":
        return None
    from engine.applier import REFUSED_WITH, STEP_FAILED

    reason = str(outcome.get("reason") or "")
    if reason.startswith(REFUSED_WITH):
        return {"why": "together", "said": None}
    if reason.startswith(STEP_FAILED):
        return {"why": "failed", "said": None}
    problems = outcome.get("problems") or []
    stopped = [p["check"] for p in problems if p.get("severity") == "refuse"]
    stopped = stopped or [p["check"] for p in problems if p.get("check") == QUOTED_BELOW]
    if stopped:
        return {"why": WHY.get(stopped[0], OTHER), "said": None}
    return {"why": SAID, "said": reason} if reason else {"why": OTHER, "said": None}
