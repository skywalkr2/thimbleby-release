"""The request that does a piece of work again (design 6.5, 7.20).

The person sends work back or asks for it to be reconsidered, or an answer changed nothing and is judged once more:
each time one new request does the same work again, with the earlier one named as where it comes from. `again_in` is the
only place that makes it, so the new run is given everything the first one was: what it is about, the side it is for,
what was attached, picked and carried, and the rest that shapes its packet.

Every field of a request is in one of the two lists below. A field that is in neither fails `tests/test_redo.py`, so a
new one is decided when it is added, never dropped unseen."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from engine.storage import WriteContext

#: What stands before the person's words when they send work back, in the note of the request that does it again.
SENT_BACK = "Sent back by the user: "

#: What the work is and what it is given. The new request has the same.
CARRIED = (
    "task",
    "person_note",
    "note_brought",
    "typed_since",
    "earlier_note",
    "about_items",
    "answers",
    "source",
    "parts",
    "follows",
    "follows_also",
    "pairs",
    "sensitivity",
    "part",
    "tag",
    "project",
    "side",
    "opened_from",
    "thread",
    "carries",
    "included",
    "attached",
    "not_attached",
    "for_message",
    "picked",
    "drafts_for",
    "mail_kind",
    "may_answer",
    "occurrence",
    "older_item",
    "source_role",
    "source_invitation",
    "asked_about",
    "asked_counts",
    "asked_series",
    # Redone work stays in the batch it was part of, so a correction never adds a line to Today.
    "intake",
    "intake_older",
    "scope",
)
#: What the new request says for itself: its own words for the note, what it is about in one form, its place in the
#: queue and the request it does again.
OWN = (
    "id",
    "note",
    "about",
    "stage_start",
    "origin",
    "state",
    "waiting",
    "created_at",
    "previous",
    "asked_before",
    "returned_from",
)
#: What happened to the earlier request: its cost and go, its run and answer, and how it stands. None of it shapes a
#: packet, or it is found again when the new one is built.
LEFT = (
    "use",
    "approval",
    "estimate_usd",
    "range_usd",
    "range_account",
    "spend_cap_usd",
    "press",
    "cause",
    "pointed",
    "read_part",
    "read_missed",
    "needs_side",
    "provenance",
    "auto_closed",
    "set_aside",
    "sort_pending",
    "folded_into",
    "held_answer",
    "stopped_answer",
    "stopped_rounds",
    "awaits_reach",
    "intake_seen",
    "held_on_today",
    "week_records",
    "week_when",
    "attempts",
    "retries",
    # A request has no stages, and what an add-on kept on it is about the run it was kept for.
    "stage",
    "ext",
    "changeset",
    "no_effect",
    "superseded_by",
    "dismissed",
    "dismissed_from",
)


def again_in(tx: Any, old: Any, said: str, w: WriteContext, now: datetime, **more: Any) -> str:
    """Queue `old`'s work again in the caller's transaction, with `said` added to its note, when the person wrote that
    one. `more` says how the new
    request names the old one (`previous` or `returned_from`) and what else it keeps. Returns the new request."""
    from engine import draft_offer

    data = old.data
    # The new request is the person's, and so is its note: a note they didn't write is kept beside it, never in it.
    theirs = data["origin"] == "pm"
    earlier = {} if theirs or not data.get("note") else {"earlier_note": data["note"]}
    start = data.get("stage_start")
    about = data.get("about") or ({"kind": start["kind"], "id": start["record"]} if start else None)
    made = tx.create(
        "request",
        {
            **{name: data[name] for name in CARRIED if data.get(name) not in (None, [], False)},
            **({"about": about} if about else {}),
            **earlier,
            "note": "\n\n".join(x for x in (data.get("note") if theirs else None, said) if x),
            "origin": "pm",
            "state": "queued",
            "waiting": "With the assistant, next in line",
            "created_at": now.isoformat(),
            **more,
        },
        w,
    )
    draft_offer.redone(tx, old, made.id, w)
    return made.id
