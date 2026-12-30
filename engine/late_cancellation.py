"""A cancellation and what it cancels, read in either order and however late (design 6.7, 6.32).

A mailbox read for the first time, or after some days, gives a cancellation when the day it is about has gone by, and
sometimes before the message it cancels. So a run on a cancellation is also shown the entries already over that it may
be about, and a run on a confirmation is shown the later mail that may have called it off. Both only narrow what the
assistant looks at: it decides whether they are about the same thing, and `entry_origin.cancel_match` whether a
call-off applies at once or asks. What a cancellation did to an entry is told there, so no fact repeats it."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from engine import provenance, related_mail
from engine.cleaning import normalize
from engine.entry_origin import delivery_numbers, not_from_mail_problem
from engine.language_words import language_words
from engine.ops import EventCancelOp, FactOp
from engine.origin import outside_words
from engine.packet_bound import words_of

#: How long after its day an entry is still shown to a run on a cancellation, and how many of them.
_DAYS_BACK = 62
_MOST = 5
#: How much of a message is searched for the words of a cancellation: it says so near its start.
_HEAD = 4000


def _words(cfg: Any) -> list[str]:
    return [str(w) for w in language_words(cfg.language, "canceled_words") or []]


def says_so(text: str, cfg: Any) -> bool:
    """Whether a message may be about a cancellation, by its words. A hint only: it chooses what a run is shown."""
    words = "|".join(re.escape(w) for w in _words(cfg))
    return bool(words) and re.search(rf"\b(?:{words})\b", text[:_HEAD], re.IGNORECASE) is not None


def over_entries(view: Any, cfg: Any, raw: str, today: date) -> str:
    """For a run on a message that may cancel something: the entries made from mail whose day has gone by, that share a
    number or a word with it, closest first. Empty when it says nothing of a cancellation or there are none."""
    from engine import series
    from engine.today import zone

    if not raw or not says_so(raw, cfg):
        return ""
    here, scope = zone(cfg), provenance.current()
    codes, said = related_mail.references_in(raw, cfg.language), words_of(raw)
    found = []
    for entry in view.list("event"):
        data = entry.data
        days = series.span(data, here)
        if days is None or not today - timedelta(days=_DAYS_BACK) <= days[1] < today or data.get("cancelled"):
            continue
        if (scope is not None and scope.hides(data)) or not_from_mail_problem(view, entry) is not None:
            continue
        numbers = related_mail.references_in(f"{data['title']}\n{delivery_numbers(entry)}", cfg.language)
        close = (len(codes & numbers), len(said & words_of(data["title"])))
        if any(close):
            found.append((close, days[1], entry))
    if not found:
        return ""
    found.sort(key=lambda row: (row[0], row[1]), reverse=True)
    lines = [
        f"- {e.id} {outside_words(view, e, e.data['title'], 'title')} ({e.data['start']})" for _, _, e in found[:_MOST]
    ]
    return (
        "Calendar entries whose day has gone by, in case this message cancels one of them. A cancellation counts "
        'however late it is read: call that entry off with "event.cancel".\n' + "\n".join(lines)
    )


def deliveries_named(view: Any, cfg: Any, raw: str, today: date) -> str:
    """The deliveries whose order or tracking number a message gives and whose day has gone by, with who brought them
    and how they stand, and the open to-dos that name that carrier: what ties a report about an order to the carrier's
    own case. Which of them it is about is the assistant's to say. Empty when it names none."""
    from engine import deliveries, series
    from engine.today import zone

    here, scope = zone(cfg), provenance.current()
    lines = []
    for entry in deliveries.named_in(view, [raw]):
        data, delivery = entry.data, entry.data["delivery"]
        days = series.span(data, here)
        if days is None or days[1] >= today or (scope is not None and scope.hides(data)):
            continue  # one still ahead is in the calendar below
        said = [_STANDS.get(str(delivery.get("status")), "")]
        said.append(f"brought by {outside_words(view, entry, delivery['carrier'])}" if delivery.get("carrier") else "")
        title = outside_words(view, entry, data["title"], "title")
        lines.append("; ".join(part for part in (f"- {entry.id} {title} ({days[1].isoformat()})", *said) if part))
        if carrier := str(delivery.get("carrier") or "").strip():
            lines.extend(
                f"  An open action names {outside_words(view, entry, carrier)} too, so it may be about this parcel: "
                f"{a.id} {outside_words(view, a, a.data['text'], 'text')}"
                for a in view.list("action")
                if a.data["status"] == "open"
                and carrier.casefold() in a.data["text"].casefold()
                and not (scope is not None and scope.hides(a.data))
            )
    if not lines:
        return ""
    return "Deliveries this message gives a number of, whose day has gone by:\n" + "\n".join(lines[:_MOST])


#: How a delivery stands, as the packet says it.
_STANDS = {"arrived": "marked delivered", "out_for_delivery": "was out for delivery", "on_its_way": "was on its way"}


def later_mail(ws: Any, store: Any, cfg: Any, saved: Any) -> str:
    """For a run on mail the person kept: the later mail that may have called off what it confirms, as outside blocks.
    Empty when there is none, as for nearly every message: only one read out of its order has later mail."""
    from engine import sides

    watched = (saved.data.get("watched") or {}) if saved is not None else {}
    if not watched.get("source"):
        return ""
    view = store.read()
    if not (said := view.titled(_words(cfg))):
        return ""
    serves = sides.watch_source_sides(view, cfg, watched["source"])

    def may_cancel(snap: Any) -> bool:
        return says_so(str(snap.data.get("title") or ""), cfg) and (
            snap.data["source"] == watched["source"]
            or sides.watch_source_sides(view, cfg, snap.data["source"]) == serves
        )

    return related_mail.packet_section(ws, store, cfg, saved, only=may_cancel, head=_LATER, among=said)


_LATER = (
    "Later mail that may have called off what this message confirms. When one of them cancels the booking, the "
    "appointment or the delivery this message confirms, it was called off: add no calendar entry, no fact and no to-do "
    "for it, and say in the summary that it was canceled. One that only looks similar, or cancels something else, "
    "cancels nothing here:"
)


def told_once(ops: list[Any]) -> list[Any]:
    """The ops without a fact that only repeats the words an entry is called off with."""
    quotes = [normalize(op.evidence.quote) for op in ops if isinstance(op, EventCancelOp)]
    if not quotes:
        return ops
    return [
        op
        for op in ops
        if not (isinstance(op, FactOp) and any(normalize(op.evidence.quote) in quote for quote in quotes))
    ]
