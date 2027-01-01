"""One message waits once (design 6.12; S-3213). Asking for the same thing to be drafted again is answered by the act
that already waits for the person's yes, and once one goes out, a twin of it that still waited is taken back.

Two acts are the same when they do the same thing about the same records for the same people. For a reply or a forward
to one saved message, other words are a change to the one that waits, since there is one answer to write; a new message
has nothing that ties it to the one waiting but its words, so with other words it is another message."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

#: The states in which an act still waits to go out, or for a look.
WAITS = ("draft", "approved", "sending", "stale", "failed", "uncertain")
#: The states in which the person may still change it or take it back.
OPEN = ("draft", "approved", "stale", "failed")
#: What the person's change to a waiting act is called where changes are listed, when it is made where the act waits.
REWORDED = "Reworded what goes out"
#: The same change as the first release kept it.
_REWORDED_BEFORE = "Reworded an act"
#: The part of a forward that holds the message it forwards, which nobody writes.
QUOTED = "quoted"
#: What a target says beyond who it is for and what it is about.
_DETAILS = (
    "folder",
    "label",
    "answer",
    "proposed_start",
    "proposed_end",
    "calendar",
    "when",
    "start",
    "end",
    "title",
    "alarm_minutes",
)


def _words(parts: Mapping[str, Any] | None) -> dict[str, str]:
    return {k: str(v).strip() for k, v in (parts or {}).items() if k != QUOTED and str(v).strip()}


def _same_people(asked: list[Mapping[str, Any]], waits: list[Mapping[str, Any]]) -> bool:
    """Whether both name the same people in the same places: by the person's id, or by the address where one side has
    only that."""
    left = list(waits)
    for one in asked:
        address = str(one.get("address") or "").strip().casefold()
        found = next(
            (
                r
                for r in left
                if (r.get("role") or "to") == (one.get("role") or "to")
                and (
                    (one.get("person") and one["person"] == r.get("person"))
                    or (address and address == str(r.get("address") or "").strip().casefold())
                )
            ),
            None,
        )
        if found is None:
            return False
        left.remove(found)
    return not left


def _own(data: Mapping[str, Any]) -> bool:
    """Whether an act is one the person could have asked for: not the engine's reminder or notice, nor a week's message,
    which has a rule of its own."""
    return not (data.get("reminder") or data.get("notice") or data.get("week"))


def _same_thing(asked: Mapping[str, Any], act: Mapping[str, Any]) -> bool:
    """Whether two acts do the same thing about the same records for the same people, whatever their words."""
    mine, theirs = asked["target"], act["target"]
    if (mine["kind"], mine["action"]) != (theirs["kind"], theirs.get("action")):
        return False
    if (asked.get("in_reply_to") or None) != (act.get("in_reply_to") or None):
        return False
    if mine["kind"] == "message":
        return _same_people(mine.get("recipients") or [], theirs.get("recipients") or [])
    return set(mine.get("about") or []) == set(theirs.get("about") or []) and all(
        (mine.get(k) or None) == (theirs.get(k) or None) for k in _DETAILS
    )


def _last_asked(view: Any, act: Any) -> dict[str, str] | None:
    """The words the act was last drafted with where it was asked for, leaving out what the person changed where it
    waits: asking again with those words asks for nothing new. Words that were asked for and taken back count no
    more."""
    asked: list[tuple[str | None, Any]] = []
    for entry in view.ledger(kind="act", record_id=act.id, fields=["parts"]):
        made = entry.get("changeset")
        if entry.get("op") == "undo":
            asked = [each for each in asked if each[0] != made] or asked
            continue
        change = view.get("changeset", made) if made else None
        if not asked or change is None or change.data.get("summary") not in (REWORDED, _REWORDED_BEFORE):
            asked.append((made, _words(entry["after"])))
    return asked[-1][1] if asked else None


def waiting(view: Any, asked: Mapping[str, Any]) -> tuple[Any, Literal["same", "other", "yours"]] | None:
    """The act that already waits for what is asked for (`target` with its `kind`, `action`, `recipients` and `about`,
    `parts` and `in_reply_to`), with what its words are: the `same` as asked for, `other` ones, or other ones that are
    the person's own (`yours`), written where it waits. With other words it is only given for an answer to a saved
    message that can still be changed. None when nothing waits."""
    found = [a for a in view.find_any("act", "status", list(WAITS)) if _own(a.data) and _same_thing(asked, a.data)]
    found.sort(key=lambda a: int(a.id.rpartition("-")[2]), reverse=True)
    words = _words(asked.get("parts"))
    for act in found:
        if _words(act.data.get("parts")) == words or _last_asked(view, act) == words:
            return act, "same"
    if asked["target"]["kind"] != "message" or not asked.get("in_reply_to"):
        return None
    act = next((a for a in found if a.data["status"] in OPEN), None)
    if act is None:
        return None
    return act, "other" if _last_asked(view, act) == _words(act.data.get("parts")) else "yours"


def left_behind(view: Any, sent: Any) -> list[Any]:
    """The acts that still wait and are the one that just went out over again: the same thing for the same people in the
    same words."""
    if not _own(sent.data):
        return []
    return [
        a
        for a in view.find_any("act", "status", list(OPEN))
        if a.id != sent.id
        and _own(a.data)
        and _same_thing(sent.data, a.data)
        and _words(a.data.get("parts")) == _words(sent.data.get("parts"))
    ]
