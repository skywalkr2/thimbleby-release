"""What one line of a record's Activity says (design 7.14): who made the change, in which words, and which ledger rows
are no news at all. Reads only; the words themselves are the wording sheet's."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from engine.contacts import reach_lists
from engine.organizations import LINK_OP
from engine.reply_lines import ANSWERED_RULE

#: The kinds of record a page is opened for in the app, so the ones whose fields a line can name.
PAGE_KINDS = (
    "action",
    "event",
    "fact",
    "note",
    "organization",
    "person",
    "project",
    "question",
    "rule",
    "series",
    "source",
    "team",
)
#: How close together the same change made twice is one line, in seconds.
SAME_WITHIN = 60
#: What makes two entries say the same, besides the op.
_SAID = ("kind", "id", "by_assistant", "from_yours", "made", "fields", "details", "unsent")
#: The app's own work on what it holds: restating records in a newer form, linking a side to its organization, putting
#: shipped rules and lists in, rewording its own lines. None of it is news about the record.
_UPKEEP = {LINK_OP, "organizations.move", "rules.seed", "lists.ensure", "outward.resource", "outward.reword"}
_UPKEEP_PREFIX = "migrate."
#: The values that stood on the person before they stood on a side: emptied by the change that puts them on one.
_ONCE_FLAT = {"role", "org", "team", "stance", "why_they_matter", "track_only", "facts_side"}


def upkeep(op: str) -> bool:
    """Whether an op is the app's work on its own data, which is no line."""
    name = op.split("#")[0]
    return name in _UPKEEP or name.startswith(_UPKEEP_PREFIX)


def whose(view: Any, changeset_id: str | None) -> tuple[bool, str | None]:
    """Whether the person asked for a change the assistant wrote (a to-do they made it from, the ask box, a note of
    theirs), and, for one it made by itself from something the person wrote elsewhere (mail they sent), the kind of
    input that was. Reading the person's mail is the assistant's work, never the person's."""
    from engine.titles import source_kind
    from engine.today_queue import watched_kind

    cs = view.get("changeset", changeset_id) if changeset_id else None
    if cs is None:
        return False, None
    request = view.get("request", cs.data["request"]) if cs.data.get("request") else None
    if cs.data.get("by_rule") == ANSWERED_RULE:
        return False, "email"
    if cs.data.get("action") or (request is not None and request.data.get("origin") == "pm"):
        return True, None
    source = view.get("source", request.data["source"]) if request is not None and request.data.get("source") else None
    watched = (source.data.get("watched") or {}) if source is not None else {}
    if not watched.get("by_you"):
        return False, None
    kind = source_kind(source.data, watched_kind=watched_kind(view, watched.get("source"), watched.get("key")))
    # A watched thing that never said what it was has no word the person would know.
    return False, kind if kind in ("email", "calendar") else None


def _sides_of(value: Any) -> dict[str, dict[str, Any]]:
    """The sides a value names, each with what it says of the person there: from memberships or a list of sides."""
    found: dict[str, dict[str, Any]] = {}
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and item.get("side"):
            found[str(item["side"])] = {k: v for k, v in item.items() if k != "side" and v not in (None, [], False, "")}
        elif isinstance(item, str) and item:
            found[item] = {}
    return found


def _reach_details(before: Any, after: Any) -> list[dict[str, Any]]:
    """Which contact details were added, taken away or changed, by their kind."""
    was, now = reach_lists(before), reach_lists(after)
    found: list[dict[str, Any]] = []
    for kind in dict.fromkeys([*was, *now]):
        old, new = ({v.casefold() for v in held.get(kind, [])} for held in (was, now))
        added, gone = len(new - old), len(old - new)
        if not added and not gone:
            continue
        did = "changed" if added and gone else "added" if added else "removed"
        what = kind if kind in ("email", "phone") else "contact"
        found.append({"did": did, "what": what, "many": max(added, gone) > 1})
    return found


def told(rows: Iterable[dict[str, Any]], side_name: Callable[[str], str]) -> tuple[list[str], list[dict[str, Any]]]:
    """What one change did, for its line: the fields it changed, in the order written, and the things said in words of
    their own (a side someone was put on or taken off, a contact detail added). What someone is on a side is named by
    what changed there (their role, their team), never by the list that holds it."""
    rows = [r for r in rows if r.get("field")]
    fields: list[str] = []
    details: list[dict[str, Any]] = []
    on_sides = any(r["field"] == "memberships" for r in rows)
    named: set[str] = set()

    def moved(did: str, sides: Iterable[str]) -> None:
        for side in sides:
            name = side_name(side)
            if name and (did + side) not in named:
                named.add(did + side)
                details.append({"did": did, "side": name})

    for row in rows:
        field, before, after = row["field"], row.get("before"), row.get("after")
        if field in ("memberships", "sides"):
            was, now = _sides_of(before), _sides_of(after)
            moved("put_on", [s for s in now if s not in was])
            moved("taken_off", [s for s in was if s not in now])
            for side in [s for s in now if s in was]:
                fields += [f for f in {**was[side], **now[side]} if was[side].get(f) != now[side].get(f)]
        elif field == "how_to_reach" and (reach := _reach_details(before, after)):
            details += reach
        elif not (on_sides and field in _ONCE_FLAT and not after):
            fields.append(field)
    if named:
        # The older, shorter form of the sides says the same again.
        fields = [f for f in fields if f not in ("side", "facts_side")]
    if not fields and not details:
        fields = [r["field"] for r in rows]
    return list(dict.fromkeys(fields)), details


def once(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries, newest first, with the same change by the same one to the same thing within a minute said once."""
    kept: list[dict[str, Any]] = []
    latest: dict[str, datetime] = {}
    for entry in entries:
        at = datetime.fromisoformat(entry["at"])
        op = "" if entry["fields"] and entry["op"].split("#")[0].startswith("record.") else entry["op"].split("#")[0]
        said = repr([op, *(entry[k] for k in _SAID)])
        if said in latest and (latest[said] - at).total_seconds() < SAME_WITHIN:
            continue
        latest[said] = at
        kept.append(entry)
    return kept
