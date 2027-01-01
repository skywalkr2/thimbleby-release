"""The day a bill is due when its own message doesn't say (S-2997): a card's or a service's statement often only says
that it is ready. The last to-do made from the same sender's mail for the same bill has the day, whether that message
gave it or the person did, and a bill is due on the same day of every month."""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import date
from typing import Any

from engine import document_dates, entry_origin, names, provenance, receipts, same_payment
from engine.dated_facts import locale_of
from engine.due_phrases import MONTH_NUMBERS
from engine.typed_note import PLAIN_WORDS, stems

_MONTH = re.compile(rf"\b(?:{'|'.join(MONTH_NUMBERS)})\b\.?(?:,? \d{{4}}\b)?", re.IGNORECASE)


def _bill(text: str) -> frozenset[str]:
    """What a to-do's words say beside the amount and the month's name, which differ from one bill to the next."""
    for amount in receipts.amounts(text):
        text = text.replace(amount, " ")
    return frozenset(stems(_MONTH.sub(" ", text)) - PLAIN_WORDS)


def next_on(day: int, today: date) -> date:
    """The next date on this day of the month, today included; the month's last day where it has no such day."""

    def on(year: int, month: int) -> date:
        return date(year, month, min(day, monthrange(year, month)[1]))

    found = on(today.year, today.month)
    if found >= today:
        return found
    return on(today.year + 1, 1) if today.month == 12 else on(today.year, today.month + 1)


def _gives_no_day(op: Any) -> bool:
    said = (op.due_words or "").strip() or (op.waiting_for or "").strip()
    return not (op.due or said or op.reply_owed)


def _may_take_one(cfg: Any, op: Any) -> bool:
    """Whether a to-do is one the rule is about: it pays something, and no day came with it."""
    return _gives_no_day(op) and same_payment.of_a_payment(cfg, op.text)


def dated(view: Any, cfg: Any, ops: list[Any]) -> list[Any] | None:
    """The to-dos from messages that have a day, which an earlier bill's is one of; None, and nothing read, when no new
    to-do in these ops pays something without a day of its own. Read before the store is locked for writing, so a big
    workspace doesn't wait for it."""
    if not any(op.op == "action.add" and _may_take_one(cfg, op) for op in ops):
        return None
    held = [a for a in view.shared_list("action") if a.data.get("due") and a.data.get("source")]
    return [a for a in held if not a.data.get("reply_owed")]


#: How many days ahead a date with no year is taken as one to come.
_SOON = 92


def _says_a_day(ctx: Any, today: date) -> bool:
    """Whether the message itself states a date that is still to come: then the day is in it, and last month's is not
    the one to take. The day it was sent isn't one, and neither is today: a statement gives the day it was made."""
    locale = locale_of(ctx.cfg) or "en-us"
    for text in map(names.without_sent_line, ctx.inputs.texts()):
        if any(day > today for day in document_dates.explicit_dates(text, locale)):
            return True
        # With no year it is the next such day, unless that is so far off that the words mean the last one.
        for month, day in document_dates.yearless_days(text):
            days = (date(today.year + n, month, min(day, monthrange(today.year + n, month)[1])) for n in (0, 1))
            if any(0 < (d - today).days <= _SOON for d in days):
                return True
    return False


def as_last_time(view: Any, ctx: Any, op: Any, source: str | None, sides: Any, today: date) -> date | None:
    """The day for a to-do that an input gives none, as the same bill's last one had it. None when there is no such
    bill of this sender's, when that one's day is still to come (then this message is about the same month), when the
    message states a day itself, and for a to-do that pays nothing: other work doesn't come round on the same day."""
    if source is None or not _may_take_one(ctx.cfg, op):
        return None
    if _says_a_day(ctx, today):
        return None
    bill = _bill(op.text)
    if not bill:
        return None
    mine = provenance.own_items(view, ctx.cfg, sides)
    earlier = [
        each
        for each in (ctx.earlier_dated if ctx.earlier_dated is not None else dated(view, ctx.cfg, [op]))
        if each.data["source"] != source
        and _bill(str(each.data.get("text") or "")) == bill
        and mine(each)
        and entry_origin.same_sender(ctx, view, each.data["source"], source)
    ]
    if not earlier:
        return None
    last = max(date.fromisoformat(str(each.data["due"])) for each in earlier)
    return None if last >= today else next_on(last.day, today)
