"""The endings one message asks for, as one question (design 7.7). A message that says several things are over makes the
assistant ask once for each to-do; the person read one message, so they are asked once: one line of Today with a box for
each to-do, and one answer for all of them.

Only endings on the same side join: one message may be about two sides, and a side's view shows nothing of the other's.
Those on no side, which every view shows, are a line of their own.

Only an ending with a plain yes or no joins (`plain`). One that asks something more (done or called off, who did it, a
note to somebody, a name, a side) keeps a line of its own, and so does the only ending a message asks for.

An answer names the steps it is about (`answer`). A step that isn't an ending of the change refuses the whole answer;
one that can't take its answer any more is left and told with its reason, and the others go on. Each ticked step is the
same release as its own yes, and each other one the same no with the same correction, so each can be taken back by
itself."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from engine import answer_groups, held_ask, held_copies
from engine.storage import StoreError

KIND = "endings"
#: Why a step was left as it was.
ANSWERED = "it was already answered"
ASKS_MORE = "it asks for more than a yes or a no now, on its own line"


def plain(held: dict[str, Any] | None, copy_key: str | None) -> bool:
    """Whether a held step is the ending of a to-do that a yes or a no answers in full."""
    return (
        copy_key is not None
        and held is not None
        and held.get("ask") in (held_ask.CLOSE, held_ask.DROP)
        and held.get("record_kind") == "action"
        and bool(held.get("record"))
        and not held.get("told")
        and not held.get("drop_notes")
    )


def gather(
    lines: list[Any], make: Callable[..., Any], sides_of: Callable[[Any], tuple[str, ...]]
) -> tuple[list[Any], dict[str, str]]:
    """The lines with two or more plain endings of one change and one side as one, in the place of the first. Returns
    them, and the key of each line that joined with the key of the one it is in. `make` builds a line, and `sides_of`
    gives the sides a line is on."""
    of: dict[str, list[Any]] = {}
    for line in lines:
        if line.kind == "held" and line.changeset and plain(line.held, line.copy_key):
            of.setdefault(":".join([KIND, line.changeset, *sides_of(line)]), []).append(line)
    several = {key: found for key, found in of.items() if len(found) > 1}
    if not several:
        return lines, {}
    joined = {part.key: key for key, found in several.items() for part in found}
    kept: list[Any] = []
    for line in lines:
        if line.key not in joined:
            kept.append(line)
        elif (parts := several[joined[line.key]])[0] is line:
            kept.append(
                make(
                    key=joined[line.key],
                    group=line.group,
                    kind=KIND,
                    count=len(parts),
                    title=line.title,
                    subject=(line.title.topic or None) if line.title is not None else None,
                    request=line.request,
                    changeset=line.changeset,
                    actions=[part.held["record"] for part in parts],
                    parts=parts,
                    untrusted=line.untrusted,
                    since=line.since,
                )
            )
    return kept, joined


@dataclass
class Answered:
    """What one answer did, by step: those `closed`, those `kept` open, and those `left` as they were, each with its
    to-do's words (`item`) and why (`reason`)."""

    closed: list[int] = field(default_factory=list)
    kept: list[int] = field(default_factory=list)
    left: list[dict[str, Any]] = field(default_factory=list)


def answer(
    store: Any,
    cfg: Any,
    people: Any,
    changeset_id: str,
    close: Iterable[int],
    keep: Iterable[int],
    *,
    ws: Any = None,
    now: datetime | None = None,
) -> Answered:
    """Close the steps in `close` and leave the to-dos of those in `keep` open, each as its own yes or no would, and
    settle the same ending asked by other messages with it. Refused, with nothing done, when a step is not an ending of
    this change, is named twice, or when none of them can take its answer."""
    from engine import backup
    from engine.applier import decline_held_many

    view = store.read()
    cs = view.get("changeset", changeset_id)
    outcomes = (cs.data.get("ops") if cs is not None else None) or []
    closing, keeping = list(dict.fromkeys(close)), list(dict.fromkeys(keep))
    if not closing and not keeping or set(closing) & set(keeping):
        raise StoreError("say for each to-do whether it closes or stays open")
    done = Answered()
    for index in [*closing, *keeping]:
        if not 0 <= index < len(outcomes) or not held_copies.ends_a_todo(outcomes[index]):
            raise StoreError("that isn't one of the endings this message asks for")
        outcome = outcomes[index]
        held = held_ask.of_outcome(view, people, outcome, cfg=cfg, outcomes=outcomes)
        if outcome["status"] != "held":
            done.left.append(_left(view, outcome, ANSWERED))
        elif not plain(held, held_copies.key_of(outcome)):
            done.left.append(_left(view, outcome, ASKS_MORE))
    out = {each["index"] for each in done.left}
    closing, keeping = [i for i in closing if i not in out], [i for i in keeping if i not in out]
    if ws is not None and closing:
        backup.backup_before_many(ws, backup.live(ws, cfg), len(closing), now)
    if keeping:
        decline_held_many(store, changeset_id, keeping, now=now)
        done.kept = keeping
    released = answer_groups.release_each(store, cfg, changeset_id, closing, ws)
    done.closed = released.released
    for skipped in released.skipped:
        done.left += [_left(view, outcomes[i], skipped["reason"]) for i in skipped["ops"]]
    if not done.closed and not done.kept:
        raise StoreError(done.left[0]["reason"])
    for index in [*done.closed, *done.kept]:
        held_copies.settle_others(store, cfg, changeset_id, index, ws=ws)
    return done


def _left(view: Any, outcome: dict[str, Any], reason: str) -> dict[str, Any]:
    found = view.get("action", outcome["op"]["id"])
    item = found.data["text"] if found is not None else outcome.get("label") or ""
    return {"index": outcome["index"], "item": item, "reason": reason}
