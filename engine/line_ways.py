"""How the person puts a line of Today away (design 7.7, "Every line has a way out").

Each kind of line in `today_queue.KINDS` is in exactly one of four places here: it has Not now, which takes it off Today
and brings it back by itself (`LATER`); it is a dated fact, with Done, Remind me later and I don't need this (`DATED`);
it already has a way of its own among its buttons (`OWN`, with the wording key of that button); or it has to be answered
or mended, for the reason said (`MUST_STAY`). A new kind without a place fails `tests/test_line_ways.py`.

Not now changes nothing about what the line asks, and one press never hides a kind of line: the note names the line."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

#: The lines Not now takes off Today, and for how long: `days` for `steward.attention.question_again_days`, `tomorrow`
#: for what is about today. One with a day of its own before then comes back on that day.
LATER: dict[str, str] = {
    "decision": "days",
    "question": "days",
    "who_is": "days",
    "owner": "days",
    "go": "days",
    "invitation": "days",
    "review": "days",
    "intake_review": "days",
    "batches": "days",
    "answer": "days",
    "needs_date": "days",
    "work_draft": "days",
    "moved": "days",
    "terms": "days",
    "nudge": "days",
    "people_offers": "days",
    "called_off": "days",
    "called_off_todos": "days",
    "promise": "days",
    "overdue": "tomorrow",
    "todo_now": "tomorrow",
    "capacity": "tomorrow",
    "since_yesterday": "tomorrow",
    "meeting_prep": "tomorrow",
    "meeting_capture": "tomorrow",
}

#: The lines that stand for several things: one put off comes back as soon as it holds something it didn't then.
_SEVERAL = ("overdue", "todo_now", "batches", "nudge", "needs_date", "endings")

#: The line about a dated fact: a deadline, renewal, expiry, warranty end or bill.
DATED = "date_reminder"

#: The lines with a way of their own, as the wording key of the button that puts them away.
OWN: dict[str, str] = {
    "held": "queue.notnow",
    "endings": "queue.notnow",
    "whose": "queue.notnow",
    "same_person": "queue.notnow",
    "escalate": "queue.notnow",
    "stale": "queue.notnow",
    "unfiled": "queue.notnow",
    "area": "queue.notnow",
    "pattern": "queue.notnow",
    "draft_offer": "queue.offer.not_now",
    "no_effect": "queue.no_effect.leave",
    "refused": "queue.refused.skip",
    "clash": "queue.clash.fine",
    "tie": "queue.tie.no",
    "same": "queue.same.no",
    "guests": "queue.guests.no",
    "attention": "queue.attention.keep",
    "reply": "queue.reply.no_reply_needed",
    "sent_check": "queue.sent_check.still_to_send",
    "quiet_promise": "queue.quiet.snooze",
    "reminder": "queue.snooze.pick",
    "reminder_digest": "queue.snooze.pick",
    "project_ending": "project_ending.keep_project",
    "backup": "queue.notnow",
    "restore": "queue.restore.cancel",
    "update": "queue.update.later",
    "updated": "queue.updated.seen",
    "addon_update": "queue.addon_update.later",
    "cost_gap": "queue.cost_gap.not_now",
    "sent_folder": "queue.sent_folder.dismiss",
    "folder_rename": "queue.folder_rename.keep",
    "account_move": "queue.account_move.not_now",
    "model_watch": "queue.model_watch.not_now",
    "model_moved": "queue.model_moved.keep",
    "switch_failed": "queue.switch_failed.keep",
    "identity": "queue.identity.keep",
    "borrow": "queue.borrow.no",
    "ended": "queue.report.not_now",
    "failing_step": "queue.report.not_now",
    "extractor": "queue.unread_file.put_away",
    "rule_review": "queue.rule_review.not_now",
    "source_gone": "queue.source_gone.wait",
    "side_needed": "queue.side_needed.leave",
}

#: The lines that stay until they are answered or mended, and why.
MUST_STAY: dict[str, str] = {
    "send": "A message is written and waits for the person's yes; nobody gets it until they answer.",
    "sends": "Messages are written and wait for the person's yes; nobody gets them until they answer.",
    "first_go": "Nothing is read until the person starts it.",
    "catch_up_go": "Work that costs money waits for the person's yes or no.",
    "intake_go": "Work that costs money waits for the person's yes or no.",
    "older_read": "A read the person asked for stopped partway, and the rest stays unread until they start it again.",
    "source_older_copy": "Nothing of the source is compared until its newer copy is back or the person takes this one.",
    "person_side": "What is kept for someone on two sides is used for none of them until the person says which.",
    "failed": "Work stopped, and nothing takes it up again until the person does.",
    "restart": "Work is held until the app restarts.",
    "stuck": "Background work stopped, so nothing on Today is being kept up to date.",
    "handover": "The synced folder can't be used until the person says which copy to keep.",
    "paused": "Work waits for an account that is paused.",
    "limit": "Work waits because the spending limit is reached.",
    "offline": "Work waits for the network.",
    "slow_work": "Work is running far behind.",
    "source_unread": "A source isn't being read, so what comes in there is missed.",
    "no_account": "Nothing can be read without an AI account.",
    "credential": "An account can't be used until its key or sign-in is mended.",
    "account_check": "An account isn't used until it passes its check.",
    "cost_read_failed": "What an account costs can't be read, so the spending shown may be wrong.",
    "work_access": "Work waits for an account the person lets see it.",
    "pack_tier": "A pack's work waits for a model that can do it.",
    "addon_off": "An add-on stopped, and what it does isn't done.",
    "forget_unfinished": "A forgetting the person asked for isn't finished.",
}

#: A row of a batch the person has opened, never a line of Today itself.
INSIDE_ANOTHER = ("batch_item",)


def ways(line: Any) -> list[str]:
    """The ways out a line's menu gives beyond the buttons of its own kind."""
    if line.kind == DATED:
        return ["done", "later", "not_needed"] if line.snooze_days else ["done", "not_needed"]
    if line.kind == "who_is":
        return ["leave_name", "later"]
    return ["later"] if line.kind in LATER else []


def holds(line: Any) -> list[str]:
    """What a line that stands for several things holds, which a later look compares with (`put_off_still`)."""
    if line.kind not in _SEVERAL:
        return []
    inside = [c for part in line.parts for c in (part.changesets or [part.key])]
    return sorted({*line.questions, *line.actions, *line.changesets, *inside})


def put_off_still(line: Any, held: list[str]) -> bool:
    """Whether a line that was put off is still only what it was then."""
    return line.kind not in _SEVERAL or set(holds(line)) <= set(held)


def back_on(cfg: Any, line: Any, today: date) -> date:
    """The day a line comes back after Not now: in the days its kind has, or on its own day when that is sooner, and
    never before tomorrow."""
    days = 1 if LATER[line.kind] == "tomorrow" else cfg.steward.attention.question_again_days
    own = [d for text in (line.needed_by, line.due, line.at) if (d := _day(text)) is not None and d > today]
    return max(today + timedelta(days=1), min([today + timedelta(days=days), *own]))


def _day(text: str | None) -> date | None:
    try:
        return datetime.fromisoformat(text).date() if text else None
    except ValueError:
        return None
