"""The review of the assistant's work, as batches on Today (design 7.7, 6.32).

One input (or one read of a source) is one batch. Only what needs a look is in it: a page draft, a question, a decision
and a new to-do, and what is held for the person's yes or was refused. Facts, sources, notes and the rest are filed
quietly: a batch with nothing to check has no line on Today and reads "Filed" in What changed.

**Confirming** a batch is the person's "All looks good": each of its changesets is marked reviewed, one `confirmed`
signal is recorded for each request (a measure of how often a look found nothing wrong, never a correction), and Undo
reopens them and marks those signals as taken back.

**Routine batches** are the ones that need no decision (`routine`): everything in them was done, so the person only
looks it over. They are not lines on Today; Handled lists them, where the batch review sheet opens and Keep or Dismiss
settles them. A batch with anything held for the person's yes, refused, or answered on a line of its own stays on Today.

**Folding** keeps batches left unopened from piling up on Today: when two or more have waited the configured number of
days, they are one line, oldest first.

Nothing here calls AI or reaches a service.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from engine.storage import Store, WriteContext

#: What needs a look when the assistant did it: the op's name, the word Today counts it under and the kind of item it is
#: in a batch.
LOOK_AT: dict[str, tuple[str, str]] = {
    "action.add": ("actions_added", "action"),
    "question.add": ("questions", "question"),
    "text.draft": ("drafts", "draft"),
    "report.draft": ("drafts", "draft"),
    "text.propose": ("drafts", "draft"),
}

#: The mark on a `confirmed` signal whose confirmation was undone: it stays on record and counts for nothing.
TAKEN_BACK = "taken back"

_PM = WriteContext(actor="pm", trust="trusted", op="review")


#: The words a batch counts under when what it did needs only a look, never the person's yes.
ROUTINE_WORDS = frozenset(word for word, _kind in LOOK_AT.values())


def routine(line: Any) -> bool:
    """Whether a batch line (`review` or `intake_review`) is only an acknowledgement: it has something to look over,
    and nothing in it is held for the person's yes, refused, or put to them on a line of their own. Such a line is
    Handled's, not Today's; any other batch stays where a decision is made."""
    if line.kind not in ("review", "intake_review") or getattr(line, "deciding", None):
        return False
    words = set(line.outcome or {})
    return bool(words) and words <= ROUTINE_WORDS


def look_word(outcome: dict[str, Any]) -> str | None:
    """The word an op's outcome is counted under when it needs a look, or None when it is filed quietly. A held op needs
    the person's yes and a refused one says that work didn't happen, so both always count; an answer changed nothing, so
    reading it is enough."""
    op = (outcome.get("op") or {}).get("op", "")
    if op == "answer":
        return None
    status = outcome.get("status")
    if status in ("held", "refused"):
        return status
    if status == "applied" and op in LOOK_AT:
        return LOOK_AT[op][0]
    return None


def item_kind(outcome: dict[str, Any]) -> str:
    """What kind of thing a batch item is: action, question or draft, and held for one waiting for the person's yes."""
    if outcome.get("status") == "held":
        return "held"
    return LOOK_AT.get((outcome.get("op") or {}).get("op", ""), ("", "other"))[1]


def person_checked(changeset: dict[str, Any] | None) -> bool:
    """Whether the person checked a change with their own Looks good. A change the app marked reviewed itself (a read
    with nothing to do, an answer that changed nothing else) is settled but was not checked by the person; one marked
    before the record said who counts as the person's."""
    found = changeset or {}
    return bool(found.get("reviewed")) and found.get("reviewed_by") != "app"


def review_of(changeset: dict[str, Any]) -> str | None:
    """How a change reads in What changed once the assistant has finished it: `filed` (nothing in it needed a look),
    `checked` (the person confirmed what did) or `unchecked`; `not_done` when every item was refused, so there is
    nothing to look over. None for a change that isn't standing as done (undone, rejected) or that did nothing."""
    if changeset.get("status") not in ("applied", "held", "partly_undone"):
        return None
    ops = changeset.get("ops") or []
    if ops and all(o.get("status") == "refused" for o in ops):
        return "not_done"
    if any(look_word(o) for o in ops):
        if person_checked(changeset):
            return "checked"
        # The app closed it itself (nothing was left to look at): not the person's check, and nothing waits for one.
        return "filed" if changeset.get("reviewed") else "unchecked"
    return "filed" if any(o.get("status") == "applied" for o in ops) else None


def applied_outcome(changeset: dict[str, Any] | None) -> str | None:
    """How a changeset that was just applied stands, for `changeset.applied`: `applied` (every op went through, or it
    has none), `held` (every op waits for the person), `refused` (every op was refused) or `mixed` (any other
    combination). None for a changeset that isn't there."""
    if changeset is None:
        return None
    states = {o.get("status") for o in changeset.get("ops") or []}
    if states <= {"applied"}:
        return "applied"
    return states.pop() if len(states) == 1 and states <= {"held", "refused"} else "mixed"


def applied_payload(store: Store, changeset_id: str) -> dict[str, Any]:
    """The `changeset.applied` payload for a changeset that was just recorded: its id, how it stands
    (`applied_outcome`) and who reviewed it if anyone has. Every place that raises the event builds it here."""
    found = store.read().get("changeset", changeset_id)
    return {
        "id": changeset_id,
        "outcome": applied_outcome(found.data if found is not None else None),
        "reviewed_by": found.data.get("reviewed_by") if found is not None else None,
    }


def waits_for_looks_good(request: dict[str, Any], changeset: dict[str, Any]) -> bool:
    """Whether a finished change waits for the person's Looks good: a request the assistant finished and handed to
    review (whatever its ops are, so a change that only filed quietly still shows the button), or a done one whose ops
    still need a look; never one whose every item was refused. The count in What changed and the menu badge both use
    this, so they match the rows that carry the button."""
    if changeset.get("status") not in ("applied", "held", "partly_undone") or review_of(changeset) == "not_done":
        return False
    state = request.get("state")
    return state == "review" or (state == "done" and review_of(changeset) == "unchecked")


def may_wait_for_looks_good(request: dict[str, Any], reviewed: Any) -> bool:
    """Whether a request could be one `waits_for_looks_good` says waits, knowing only whether its change is marked
    reviewed (the person confirmed it, or the app closed it itself): a done request whose change is marked never waits.
    For narrowing what to read; `waits_for_looks_good` still decides."""
    return request.get("state") == "review" or not reviewed


@dataclass
class Confirmed:
    """What confirming a batch did, for Undo: the changesets marked reviewed and the signals recorded."""

    changesets: list[str]
    signals: list[str]


def confirm(store: Store, changeset_ids: list[str], now: datetime | None = None) -> Confirmed:
    """The person's "All looks good" for a batch: each changeset not yet reviewed is marked reviewed (its request done)
    and one `confirmed` signal is recorded for its request. A changeset that doesn't exist or is already reviewed is
    left as it is, so pressing it twice does nothing the second time."""
    from engine.dispatcher import looks_good, signal

    now = now or datetime.now(UTC)
    done: list[str] = []
    signals: list[str] = []
    for changeset_id in dict.fromkeys(changeset_ids):
        found = store.read().get("changeset", changeset_id)
        if found is None or found.data.get("reviewed"):
            continue
        looks_good(store, changeset_id)
        signals.append(signal(store, "confirmed", [found.data["request"]], now=now, changeset=changeset_id))
        done.append(changeset_id)
    return Confirmed(done, signals)


def dismiss(store: Store, changeset_ids: list[str], now: datetime | None = None, *, routine: bool = False) -> Confirmed:
    """The person's "Dismiss" for a batch in which every item was refused: nothing was done, so there is nothing to
    confirm. Each changeset is marked reviewed (its request done, so the line leaves Today) and one `dismissed` signal
    is recorded for its request. A changeset that applied or holds anything is refused, since that has something to look
    over; one already reviewed is left as it is. With `routine` (a batch in Handled that needs no decision), what was
    applied may be dismissed unlooked-at, but a changeset that still holds something for the person's yes is refused.
    Undo is `unconfirm`."""
    from engine.dispatcher import looks_good, signal

    now = now or datetime.now(UTC)
    done: list[str] = []
    signals: list[str] = []
    for changeset_id in dict.fromkeys(changeset_ids):
        found = store.read().get("changeset", changeset_id)
        if found is None or found.data.get("reviewed"):
            continue
        kept = ("held",) if routine else ("applied", "held")
        if any(o.get("status") in kept for o in found.data.get("ops") or []):
            raise ValueError("this has something to look over, so it can't be dismissed")
        looks_good(store, changeset_id, "dismissed")
        signals.append(signal(store, "dismissed", [found.data["request"]], now=now, changeset=changeset_id))
        done.append(changeset_id)
    return Confirmed(done, signals)


def take_back(store: Store, changeset_id: str) -> int:
    """Take back the `confirmed` signals recorded for one changeset, as Undo of a Looks good on its row does: they stay
    on record marked as taken back, in one transaction. Returns how many were marked."""
    with store.transaction() as tx:
        found = [
            s
            for s in tx.find("signal", {"kind": "confirmed", "changeset": changeset_id})
            if s.data.get("note") != TAKEN_BACK
        ]
        for one in found:
            tx.update(
                "signal",
                one.id,
                {"note": TAKEN_BACK},
                WriteContext(actor="pm", trust="trusted", op="review.take_back"),
                read_version=one.version,
            )
    return len(found)


def unconfirm(store: Store, changeset_ids: list[str], signal_ids: list[str]) -> int:
    """Undo `confirm`: the changesets are to be looked over again, and the signals stay on record marked as taken back.
    Returns how many changesets were reopened."""
    reopened = 0
    for changeset_id in dict.fromkeys(changeset_ids):
        with store.transaction() as tx:
            cs = tx.get("changeset", changeset_id)
            if cs is None or not cs.data.get("reviewed"):
                continue
            tx.update("changeset", changeset_id, {"reviewed": False, "reviewed_by": None}, _PM, read_version=cs.version)
            req = tx.get("request", cs.data["request"])
            if req is not None:
                tx.update("request", req.id, {"state": "review"}, _PM, read_version=req.version)
            reopened += 1
    for signal_id in dict.fromkeys(signal_ids):
        found = store.read().get("signal", signal_id)
        if (
            found is None
            or found.data["kind"] not in ("confirmed", "dismissed")
            or found.data.get("note") == TAKEN_BACK
        ):
            continue
        with store.transaction() as tx:
            tx.update(
                "signal",
                signal_id,
                {"note": TAKEN_BACK},
                WriteContext(actor="pm", trust="trusted", op="review.take_back"),
                read_version=found.version,
            )
    return reopened


def fold(lines: list[Any], now: datetime, after_days: int, make: Any) -> list[Any]:
    """Batches left unopened fold into one line: when at least two `review` or `intake_review` lines have waited
    `after_days` days, they become one line (`batches`, `count` of them, `parts` the lines, oldest first, `at` when the
    oldest came in), put where the oldest was. Zero turns folding off."""
    if after_days <= 0:
        return lines
    old = [
        line
        for line in lines
        if line.kind in ("review", "intake_review") and line.since and _age_days(now, line.since) >= after_days
    ]
    if len(old) < 2:
        return lines
    old.sort(key=lambda line: (line.since, line.key))
    total: dict[str, int] = {}
    for line in old:
        for word, n in line.outcome.items():
            total[word] = total.get(word, 0) + n
    folded = make(
        key="batches",
        group="review",
        kind="batches",
        count=len(old),
        outcome=total,
        parts=old,
        changesets=[c for line in old for c in line.changesets],
        at=old[0].since,
        since=old[0].since,
    )
    out: list[Any] = []
    placed = False
    for line in lines:
        if any(line is each for each in old):
            if not placed:
                out.append(folded)
                placed = True
            continue
        out.append(line)
    return out


def _age_days(now: datetime, stamp: str) -> int:
    at = datetime.fromisoformat(stamp)
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    return (now - at).days
