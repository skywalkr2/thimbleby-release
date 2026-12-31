"""What the assistant did, as the changes it made: which are new to the person, and which are a line on Today (design
7.7, 6.32, "Act, or ask one thing" in 6.7).

What was done is done, with its Undo: nothing here waits for the person's yes, and no list is approved. One input (or
one read of a source) is one batch. A page draft, a question and a new to-do are worth a look; facts, sources, notes and
the rest are filed quietly.

**New** is what the person has not been shown yet. Opening a list that shows the assistant's work (`shown`) counts all
of it as looked at: each change is marked reviewed by the app, never as the person's own check, and no signal is
recorded, since being shown something says nothing about whether it was right.

**On Today** a batch is a line only while something in it was refused, which the person may correct or dismiss. What
waits for their yes is a line of its own; the rest is in what the assistant did.

**Folding** keeps batches left unopened from piling up on Today: when two or more have waited the configured number of
days, they are one line, oldest first.

Nothing here calls AI or reaches a service.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from engine.action_reads import open_only
from engine.reply_lines import QUOTED_BELOW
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

#: The mark on a signal whose act was undone: it stays on record and counts for nothing.
TAKEN_BACK = "taken back"

_PM = WriteContext(actor="pm", trust="trusted", op="review")
_SHOWN = WriteContext(actor="engine", trust="trusted", op="review.shown")


#: The words a batch counts under when what it did needs only a look, never the person's yes.
ROUTINE_WORDS = frozenset(word for word, _kind in LOOK_AT.values())


def only_done(outcome: dict[str, int] | None) -> bool:
    """Whether the words a batch counts under are all for what was done: nothing refused, nothing held."""
    words = set(outcome or {})
    return bool(words) and words <= ROUTINE_WORDS


def routine(line: Any) -> bool:
    """Whether a batch line (`review` or `intake_review`) holds only what was done: it is in what the assistant did,
    not a line of Today. What the change asks the person is on lines of its own, so it makes no difference here."""
    return line.kind in ("review", "intake_review") and only_done(line.outcome)


#: What is only worth knowing: when it can't be recorded from someone else's message, nothing waits on it.
_ONLY_TO_KNOW = ("fact", "note", "glossary.add", "glossary.update", "lesson.add", "style.add")


def _only_to_know(op: dict[str, Any]) -> bool:
    return op.get("op") in _ONLY_TO_KNOW or (op.get("op") == "event.add" and bool(op.get("delivery")))


def already_there(view: Any, outcome: dict[str, Any]) -> bool:
    """Whether a to-do that wasn't recorded is one the person has open in the very same words: there is nothing to add
    or to say about it, and adding it would make a second one."""
    op = outcome.get("op") or {}
    if view is None or outcome.get("status") != "refused" or op.get("op") != "action.add":
        return False
    words = _plain(op.get("text"))
    return bool(words) and any(_plain(a.data.get("text")) == words for a in open_only(view))


def _plain(text: Any) -> str:
    return " ".join(str(text or "").split()).rstrip(".").casefold()


def look_word(outcome: dict[str, Any], *, outside: bool = False) -> str | None:
    """The word an op's outcome is counted under when it needs a look, or None when it is filed quietly. A held op needs
    the person's yes and a refused one says that work didn't happen, so both count; an answer changed nothing, so
    reading it is enough. With `outside` (the change was read from someone else's message), a refused step that was only
    worth knowing (a fact, a word, a parcel) is told in what the assistant did and never asks for a look."""
    op = (outcome.get("op") or {}).get("op", "")
    if op == "answer":
        return None
    status = outcome.get("status")
    if status == "refused" and outside and _only_to_know(outcome.get("op") or {}):
        return None
    if status == "refused" and any(p.get("check") == QUOTED_BELOW for p in outcome.get("problems") or []):
        return None  # someone else's words below the person's own reply: they were read when that message came
    if status in ("held", "refused"):
        return status
    if status == "applied" and op in LOOK_AT:
        return LOOK_AT[op][0]
    return None


def from_someone(changeset: dict[str, Any], origin: str | None) -> bool:
    """Whether a change was read from someone else's message: it holds outside words, and its request (`origin`) isn't
    one the person handed in or sent back themselves, whose own words may be among what was refused."""
    return changeset.get("trust") == "untrusted" and origin != "pm"


def item_kind(outcome: dict[str, Any]) -> str:
    """What kind of thing a batch item is: action, question or draft, and held for one waiting for the person's yes."""
    if outcome.get("status") == "held":
        return "held"
    return LOOK_AT.get((outcome.get("op") or {}).get("op", ""), ("", "other"))[1]


def review_of(changeset: dict[str, Any], origin: str | None = None) -> str | None:
    """How a change reads in What changed once the assistant has finished it: `filed` (nothing in it is worth a look),
    `new` (the person has not been shown it) or `seen`; `not_done` when every item was refused. None for a change that
    isn't standing as done (undone, rejected by the person) or that did nothing. `origin` is its request's."""
    ops = changeset.get("ops") or []
    if changeset.get("status") == "rejected" and ops and all(o.get("status") == "refused" for o in ops):
        return "not_done"
    if changeset.get("status") not in ("applied", "held", "partly_undone"):
        return None
    if ops and all(o.get("status") == "refused" for o in ops):
        return "not_done"
    if any(look_word(o, outside=from_someone(changeset, origin)) for o in ops):
        return "seen" if changeset.get("reviewed") else "new"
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


def is_new(request: dict[str, Any], changeset: dict[str, Any]) -> bool:
    """Whether a finished change is new to the person: a request the assistant finished and handed over (whatever its
    ops are), or a done one with something worth a look, that no opened list has shown yet; never one whose every item
    was refused. The New view of What changed and the menu badge both use this, so they agree."""
    if changeset.get("status") not in ("applied", "held", "partly_undone") or review_of(changeset) == "not_done":
        return False
    state = request.get("state")
    return state == "review" or (state == "done" and review_of(changeset, request.get("origin")) == "new")


def may_be_new(request: dict[str, Any], reviewed: Any) -> bool:
    """Whether a request could be one `is_new` says is new, knowing only whether its change is marked reviewed: a done
    request whose change is marked never is. For narrowing what to read; `is_new` still decides."""
    return request.get("state") == "review" or not reviewed


def shown(store: Store) -> list[str]:
    """The person opened a list that shows what the assistant did: every finished change counts as looked at. Each is
    marked reviewed by the app and its request done; one that refused something worth a look keeps its line on Today,
    where the person corrects or dismisses it. Returns the changesets marked."""
    view = store.read()
    waiting = {r.data["changeset"]: r for r in view.find("request", {"state": "review"}) if r.data.get("changeset")}
    unseen = [cs_id for cs_id, marked, _status in view.project("changeset", ("reviewed", "status")) if not marked]
    for request in view.requests_of_changesets(unseen):
        if request.data.get("state") == "done":
            waiting.setdefault(request.data["changeset"], request)
    changes = view.get_many("changeset", set(waiting))
    ready = [
        cs_id
        for cs_id, request in waiting.items()
        if (cs := changes.get(cs_id)) is not None
        and is_new(request.data, cs.data)
        and not request.data.get("dismissed")
        and not any(
            look_word(o, outside=from_someone(cs.data, request.data.get("origin"))) == "refused"
            for o in cs.data.get("ops") or []
        )
    ]
    if not ready:
        return []
    with store.transaction() as tx:
        for cs_id in ready:
            cs = tx.get("changeset", cs_id)
            if not cs.data.get("reviewed"):
                marks = {"reviewed": True, "reviewed_by": "app"}
                tx.update("changeset", cs_id, marks, _SHOWN, read_version=cs.version)
            request = tx.get("request", waiting[cs_id].id)
            if request.data["state"] == "review":
                done = {"state": "done", "waiting": None}
                tx.update("request", request.id, done, _SHOWN, read_version=request.version)
    return ready


def dismissable(changeset: dict[str, Any]) -> bool:
    """Whether the person may dismiss a change: something in it was refused, so it has a line on Today, and nothing in
    it still asks them for a yes, which is answered instead."""
    statuses = {o.get("status") for o in changeset.get("ops") or []}
    return "refused" in statuses and "held" not in statuses and not changeset.get("reviewed")


@dataclass
class Dismissed:
    """What dismissing a batch did, for Undo: the changesets marked reviewed and the signals recorded."""

    changesets: list[str]
    signals: list[str]


def dismiss(store: Store, changeset_ids: list[str], now: datetime | None = None) -> Dismissed:
    """The person's "Dismiss" for a batch in which something was refused: they saw it and let it go. Each changeset is
    marked reviewed (its request done, so the line leaves Today) and one `dismissed` signal is recorded for its request;
    what was applied stays as it is. A changeset that still holds something for the person's yes is refused, since that
    is answered, not dismissed; one already reviewed is left as it is. Undo is `bring_back`."""
    from engine.dispatcher import looks_good, signal

    now = now or datetime.now(UTC)
    done: list[str] = []
    signals: list[str] = []
    for changeset_id in dict.fromkeys(changeset_ids):
        found = store.read().get("changeset", changeset_id)
        if found is None or found.data.get("reviewed"):
            continue
        if any(o.get("status") == "held" for o in found.data.get("ops") or []):
            raise ValueError("this has something only you can answer, so it can't be dismissed")
        looks_good(store, changeset_id, "dismissed")
        signals.append(signal(store, "dismissed", [found.data["request"]], now=now, changeset=changeset_id))
        done.append(changeset_id)
    return Dismissed(done, signals)


def bring_back(store: Store, changeset_ids: list[str], signal_ids: list[str]) -> int:
    """Undo `dismiss`: the changesets are lines of Today again, and the signals stay on record marked as taken back.
    Returns how many changesets were brought back."""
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
        if found is None or found.data["kind"] != "dismissed" or found.data.get("note") == TAKEN_BACK:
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
