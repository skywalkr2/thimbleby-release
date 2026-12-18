"""The actions still to do, read once for a whole read scope.

Most of a long-used workspace's actions are finished, and a screen that lists what is open or waiting needs only the few
that are not. This is the one read of those: the live actions that are open or held, found through the index on an
action's status, so the finished ones are never read or parsed, in id order and the same records `shared_list` gives for
them. When the scope has already read every action whole (parsed or not), that read answers instead, so nothing is
read twice. Every caller in the scope gets the same records, so none may change what it gets."""

from __future__ import annotations

from typing import Any

from engine.storage import frozen
from engine.storage.store import Stored

#: The statuses of an action that is still to do: ready to be worked on, or held for an owner.
STILL_TO_DO = ("open", "held")


def _frozen(records: list[Stored]) -> list[Stored]:
    if not frozen.FREEZE_SHARED:
        return records
    return [Stored(r.kind, r.id, r.version, r.deleted, frozen.freeze(r.data)) for r in records]


def still_to_do(view: Any) -> list[Stored]:
    """The live actions that are open or held, in id order."""
    if view.shared_loaded("action"):
        return [r for r in view.shared_list("action") if r.data["status"] in STILL_TO_DO]

    if view.listed_whole("action"):
        # Every action's stored text is already in hand: only those holding one of the statuses are parsed.
        return [r for r in view.shared_valued("action", "status", STILL_TO_DO) if r.data["status"] in STILL_TO_DO]

    def build() -> list[Stored]:
        return _frozen(view.find_any("action", "status", STILL_TO_DO))

    return view.derived(("actions still to do",), build)


def open_only(view: Any) -> list[Stored]:
    """The live actions that are open, in id order."""
    return [r for r in still_to_do(view) if r.data["status"] == "open"]
