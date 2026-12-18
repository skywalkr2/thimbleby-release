"""The time-bound work a stopped assistant is known to hold up, from records that already exist.

Queued or running requests name the record their work is about (`Request.about`). When that record carries a time of its
own (a question's Needed by, an action's due day or reminder), the request's stop holds that work up from then. Nothing
is invented: a record with no time contributes nothing, and a stop with no such work known has no time (Today ranks it
by the undated fallback)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

#: The fields of a record, in order, that say when it needs attention.
TIME_FIELDS = ("needed_by", "remind_at", "due")


def holding_up(reader: Any, requests: Iterable[Any], earliest: Any, keep: Any = None) -> list[dict[str, str]]:
    """The records with a time that the given requests are about: each as its id, its words and its earliest time.
    `earliest` picks the earliest of several time texts (or None for none); `keep` says whether a record is in
    scope (a named-side view keeps only that side's work); one left out contributes no words and no time."""
    found: dict[str, dict[str, str]] = {}
    for request in requests:
        about = request.data.get("about") or {}
        record = reader.get(about.get("kind"), about.get("id")) if about.get("kind") and about.get("id") else None
        if record is None or record.id in found or (keep is not None and not keep(record)):
            continue
        times = [str(record.data[f]) for f in TIME_FIELDS if record.data.get(f)]
        when = earliest(times)
        if when is None:
            continue
        words = str(record.data.get("text") or record.data.get("title") or record.data.get("name") or "")
        found[record.id] = {"action": record.id, "text": words, "due": when}
    return sorted(found.values(), key=lambda b: (b["due"], b["action"]))
