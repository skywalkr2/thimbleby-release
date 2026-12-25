"""Putting off the chase of something already sent, to a time the person chooses (design 6.10, 7.5).

A deferral is not a second record: the item keeps its own record, its sent date and its first wait, and the person's
choice is one snooze signal on it (the kind Today's quiet-promise snooze already records), read by every list that would
chase it. This is the one rule: `put_off` says whether an item is off the chase today, and Today's lines, Follow-ups'
Waiting and the people views all ask it. Taking the signal back (`suggestions.take_back`, the Undo) brings the item back
at once."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

#: The line key a deferral is recorded under, by the item's id.
KEY = "defer:{id}"
#: The key Today's quiet-promise line is snoozed under; it puts the same action off, so the two agree.
QUIET_KEY = "quiet_promise:{id}"


class DeferError(ValueError):
    """The item can't be put off (it has not been sent, is closed, or the day is not after today)."""


def put_off(view: Any, today: date) -> dict[str, tuple[date, str]]:
    """The items whose chase is off until a later day: each id to the day it comes back and the signal that holds it.
    Reads Follow-ups' own deferral and Today's quiet-promise snooze alike; a signal taken back, or whose day has come,
    no longer holds. Read it once and look items up in it."""
    from engine import suggestions

    found: dict[str, tuple[date, str]] = {}
    for key, held in suggestions.snoozed_by(view, today).items():
        for prefix in (KEY.format(id=""), QUIET_KEY.format(id="")):
            if key.startswith(prefix) and len(key) > len(prefix):
                item = key[len(prefix) :]
                if item not in found or held[0] > found[item][0]:
                    found[item] = held
    return found


def defer(store: Any, cfg: Any, kind: str, item_id: str, until: date, today: date, now: datetime) -> str:
    """Put off the chase of a sent question, an action someone was told about or a promise someone else made, until
    `until` (after today). Returns the signal's id, which `suggestions.take_back` undoes. Nothing about the item
    changes."""
    from engine import promises, suggestions

    if until <= today:
        raise DeferError("choose a day after today")
    found = store.read().get(kind, item_id)
    if found is None:
        raise DeferError("that isn't there")
    d = found.data
    if kind == "question":
        if d["status"] != "sent":
            raise DeferError("only a question that has been sent can be put off")
    elif kind == "action":
        # A promise someone else made is waited on from the start: they know it, whether or not the person ever wrote.
        others = any(o.get("person") != cfg.workspace.user.person for o in d.get("owners") or [])
        if d["status"] != "open" or not (d.get("told") or (promises.is_promise(d) and others)):
            raise DeferError("only a to-do someone was told about can be put off")
    else:
        raise DeferError("only a question or a to-do can be put off")
    return suggestions.snooze(store, cfg, KEY.format(id=item_id), [item_id], until, now)


def touched_families(store: Any, after: int, kinds: list[str]) -> list[str]:
    """The screen families the writes after ledger position `after` touch beyond what their kinds name: Follow-ups and
    the people views, when a signal that puts an item off (or takes that back) was written, or a signal was removed (an
    Undo of a put-off removes its signal, and a removed record no longer says its kind). A signal of any other kind (a
    kept review, a correction) leaves both as they were."""
    if "signal" not in kinds:
        return []
    view = store.read()
    for signal_id in view.changed_ids(after, "signal"):
        record = view.get("signal", signal_id)
        if record is None or record.data.get("kind") == "suggestion_dismissed":
            return ["followups", "people"]
    return []
