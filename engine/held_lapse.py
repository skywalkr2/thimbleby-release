"""A question about a proposed change stays until it is answered (design 6.7, "Act, or ask one thing"): the person says
yes or no, puts it off, or a later input settles it. Until then nothing is applied and what the person had stands.

What closes a step that would wait, with no answer to this one, is kept here. The same words never ask the same thing a
second time, whichever message carries them, once the person said no (`settled_before`) or while they are still being
asked. What the person types anew asks anew, and Undo of the no asks again. Someone a message names whom the person
never wrote to isn't asked about at all (`NOT_WRITTEN`). A question about an item that ended, or about something changed
since it was asked, is settled (`settle`): a yes to it could do nothing. Each is kept on the step (`lapsed`, a name an
earlier version gave it), what the assistant did says why, and Undo asks it (`ask_again`): so does a step an earlier
version closed because nobody answered it."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from engine import held_copies, side_needed
from engine.local_day import maybe_day, zone_of
from engine.new_refs import referenced
from engine.storage import StoreError, WriteContext

#: What the assistant did says of a step nobody answered.
NO_ANSWER = "No answer, so I left it as it was"
#: Why a held step is over when the person said no to it.
DECLINED_REASON = "You kept it as it was."
#: What the assistant did says of a step the person already said no to in the same words.
SAID_NO = "You said no to this before, so I left it as it was"
#: What the assistant did says of a step the same words, in another message, already ask about.
ASKED = "I already ask you this from another message"
#: What the assistant did says of a question something newer already settled: its item ended, or what it would set was
#: changed since it was asked.
SETTLED = "This was settled since, so I stopped asking"
#: Why someone a message names isn't added to the people on file: nobody is asked about people they never wrote to.
NOT_WRITTEN = "You haven't written to them, so I didn't add them to People"
_ENGINE = WriteContext(actor="engine", trust="trusted", op="changeset.asked_now")
_SETTLES = WriteContext(actor="engine", trust="trusted", op="changeset.settle")
_PM = WriteContext(actor="pm", trust="trusted", op="changeset.unlapse")


def _event_day(view: Any, event: Any) -> Any:
    found = view.get("event", event) if isinstance(event, str) and event else None
    return found.data.get("start") if found is not None else None


def days_about(view: Any, op: dict[str, Any]) -> list[Any]:
    """The moments a proposed change is about, as they are written: the day a thing is on now and the one it would move
    to. Empty for a change that is about no day."""
    name = op.get("op")
    if name == "action.move":
        found = view.get("action", op.get("id") or "")
        return [op.get("due"), found.data.get("due") if found is not None else None]
    if name == "record.set" and op.get("field") in ("due", "needed_by", "target", "remind_at"):
        found = view.get(op.get("kind") or "", op.get("id") or "")
        return [op.get("value"), found.data.get(op["field"]) if found is not None else None]
    if name in ("event.set", "event.cancel", "event.guests"):
        return [op.get("start"), _event_day(view, op.get("id"))]
    if name in ("agenda.add", "action.tie", "series.link"):
        return [_event_day(view, op.get("event"))]
    if name in ("event.add", "person.away"):
        return [op.get("start")]
    if name == "fact":
        return [op.get("on")]
    if name == "action.add":
        return [op.get("due")]
    return []


def _asked_on(cfg: Any, outcome: dict[str, Any], asked_at: str | None) -> date | None:
    """The day a held step was asked. A question brought back by Undo is asked again from that day (`asked_at` on the
    step)."""
    return maybe_day(outcome.get("asked_at") or asked_at, zone_of(cfg)) if cfg is not None else None


#: The steps that arrange something still to come, whose words are out of date once the day they name has passed.
_AHEAD = ("action.move", "agenda.add", "event.add", "event.cancel", "event.set", "record.set")


def day_passed(
    view: Any, cfg: Any, outcome: dict[str, Any], asked_at: str | None, now: datetime | None = None
) -> date | None:
    """The day a question would set or is about, when that day came and went after it was asked; else None."""
    op = outcome.get("op") or {}
    asked = _asked_on(cfg, outcome, asked_at)
    if asked is None or op.get("op") not in _AHEAD or outcome.get("status") != "held":
        return None
    here = zone_of(cfg)
    day = next((d for value in days_about(view, op) if (d := maybe_day(value, here)) is not None), None)
    return day if day is not None and asked <= day < (now or datetime.now(UTC)).astimezone(here).date() else None


# ---- the same words never ask twice ----------------------------------------------------------------------------------


def _asked_key(op: dict[str, Any]) -> tuple[str, str] | None:
    """What a step asks and the words it asks it from, as two texts compared; None for a step with no words, or one
    that names a record another step of its answer makes. A change to a record is the same question whatever value was
    read out of the same words; something added is the same only when it adds the same."""
    quote = " ".join(str((op.get("evidence") or {}).get("quote") or "").split()).casefold()
    if not quote or referenced(op):
        return None
    if op.get("id"):
        about = "|".join(str(op.get(k) or "") for k in ("op", "kind", "id", "field"))
    else:
        about = held_copies.step_key(op)
    return about, quote


def _attempts(view: Any, request_id: str) -> set[str]:
    """A request and the earlier ones it does over: all of them read one message."""
    found: set[str] = set()
    while request_id and request_id not in found:
        found.add(request_id)
        request = view.get("request", request_id)
        request_id = (request.data.get("previous") or request.data.get("returned_from")) if request is not None else ""
    return found


def settled_before(
    view: Any, outcome: dict[str, Any], request: str | None = None, *, typed: bool = False
) -> str | None:
    """What the assistant did says of a step whose words asked the same thing before: the person said no (`SAID_NO`),
    or another message's question about it, from the same words, is still open with another value (`ASKED`; one that
    does exactly the same is a copy, answered with it, `engine.held_copies`). None when it is to be asked. `request` is
    the request the step comes from. With `typed`, the step rests on what the person typed for it: only what the same
    message already asked counts."""
    if outcome.get("status") != "held" or outcome.get("question") or side_needed.is_waiting(outcome):
        return None
    op = outcome.get("op") or {}
    key = _asked_key(op)
    if key is None:
        return None
    mine = _attempts(view, request) if request else set()

    def asked_in(mark: str) -> Any:
        for change in view.shared_mentioning("changeset", mark):
            same = change.data.get("request") in mine
            if same or not typed:
                yield from ((o, same) for o in change.data.get("ops") or [] if _asked_key(o.get("op") or {}) == key)

    if any(o.get("reason") == DECLINED_REASON for o, _ in asked_in(DECLINED_REASON)):
        return SAID_NO
    # An earlier attempt at the same message is replaced by this one, so its question is never the one to leave open.
    does = held_copies.step_key(op)
    still = (
        o.get("status") == "held" and not same and held_copies.step_key(o.get("op") or {}) != does
        for o, same in asked_in('"held"')
    )
    return ASKED if any(still) else None


# ---- a question something newer settled ------------------------------------------------------------------------------

#: The field a step sets, for the steps that name one record by `id`; `record.set` names its own.
_SETS = {
    "action.move": ("due",),
    "action.owners": ("owners",),
    "action.hold": ("on_hold",),
    "action.unhold": ("on_hold",),
    "action.repeat": ("repeat",),
    "event.set": ("start", "end"),
}
#: Steps about one record that mean nothing once it has ended, and what says it has: its kind, and the states.
_ENDED = {
    "action": ("status", ("done", "dropped")),
    "question": ("status", ("answered", "dropped")),
    "event": ("cancelled", (True,)),
}
_ABOUT_AN_OPEN_ONE = ("action.", "event.", "question.done", "question.drop", "question.move")


def _with_it(outcomes: list[dict[str, Any]], index: int) -> list[int]:
    """The held steps that go with this one: the ones that name what it would have made, and the ones that name what
    those would have."""
    found = [index]
    for each in found:
        found += [
            o["index"]
            for o in outcomes
            if o["status"] == "held"
            and o["index"] not in found
            and (o.get("waits_for") == each or any(n == each for n, _ in referenced(o["op"])))
        ]
    return found[1:]


def _is_settled(view: Any, change: Any, outcome: dict[str, Any]) -> bool:
    """Whether something newer settled what a held step asks: the to-do, question or entry it is about is gone or
    ended, or the field it would set has another value than when it was asked."""
    op = outcome.get("op") or {}
    name, record_id = str(op.get("op") or ""), op.get("id")
    if outcome.get("status") != "held" or outcome.get("question") or not isinstance(record_id, str):
        return False
    kind = str(op.get("kind") or "") if name == "record.set" else name.split(".")[0]
    fields = (str(op.get("field")),) if name == "record.set" else _SETS.get(name, ())
    if not record_id or referenced(op) or not (fields or name.startswith(_ABOUT_AN_OPEN_ONE)):
        return False
    found = view.get(kind, record_id)
    if found is None:
        return view.get(kind, record_id, include_deleted=True) is not None
    field, over = _ENDED.get(kind, ("", ()))
    if (
        field
        and found.data.get(field) in over
        and field not in fields
        and name.startswith((*_ABOUT_AN_OPEN_ONE, "record."))
    ):
        return True
    asked = view.ledger(kind="changeset", record_id=change.id)
    if not asked:
        return False
    again = outcome.get("asked_at")
    later = [
        row
        for row in view.ledger(kind=kind, record_id=record_id, fields=fields)
        if (row["at"] > again if again else row["seq"] > asked[0]["seq"]) and row.get("changeset") != change.id
    ]
    first = {row["field"]: row for row in reversed(later)}
    return any(found.data.get(name) != row.get("before") for name, row in first.items())


def settle(store: Any, now: datetime | None = None) -> list[tuple[str, int]]:
    """Close every question something newer settled, each with the steps that depended on it: a yes to it could do
    nothing. What the person has stands. Running it again changes nothing. Returns the steps closed, as (change,
    index)."""
    now = now or datetime.now(UTC)
    closed: list[tuple[str, int]] = []
    view = store.read()
    for change in view.shared_mentioning("changeset", '"held"'):
        outcomes = change.data.get("ops") or []
        over: dict[int, int | None] = {}
        for outcome in outcomes:
            if outcome["index"] not in over and _is_settled(view, change, outcome):
                over[outcome["index"]] = None
                over |= {i: outcome["index"] for i in _with_it(outcomes, outcome["index"]) if i not in over}
        if not over:
            continue
        with store.transaction() as tx:
            current = tx.get("changeset", change.id)
            if current is None or current.version != change.version:
                continue  # answered this moment: the next look sees it as it is now
            for outcome in current.data["ops"]:
                if (index := outcome["index"]) in over:
                    outcome["lapsed"] = {"at": now.isoformat(), "reason": outcome.get("reason"), "with": over[index]}
                    outcome.update(status="undone", reason=SETTLED)
                    closed.append((change.id, index))
            still = "held" if any(o["status"] == "held" for o in current.data["ops"]) else "applied"
            changes = {"ops": current.data["ops"], "status": still}
            tx.update("changeset", change.id, changes, _SETTLES, read_version=current.version)
    return closed


# ---- how a step was closed, and its Undo -----------------------------------------------------------------------------


def how_closed(outcome: dict[str, Any]) -> str | None:
    """How a step with no answer of its own is over: `said_no` when the person said no to the same words before,
    `not_added` for someone the person never wrote to, `asked` when the same words already ask it in another message,
    `settled` when something newer settled it,
    `no_answer` for one an earlier version closed because nobody answered it. None for any other step."""
    if not outcome.get("lapsed"):
        return None
    return {SAID_NO: "said_no", NOT_WRITTEN: "not_added", ASKED: "asked", SETTLED: "settled"}.get(
        str(outcome.get("reason")), "no_answer"
    )


def count_from(store: Any, now: datetime | None = None) -> None:
    """Take every question that waits as asked now: for a workspace made from a history written long before it, whose
    questions nobody has been shown yet, so none says that its day has passed while it waited."""
    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        for waiting in store.read().shared_mentioning("changeset", '"held"'):
            change = tx.get("changeset", waiting.id)
            for outcome in change.data["ops"]:
                if outcome["status"] == "held":
                    outcome["asked_at"] = now.isoformat()
            tx.update("changeset", change.id, {"ops": change.data["ops"]}, _ENGINE, read_version=change.version)


def ask_again(store: Any, changeset_id: str, index: int, now: datetime | None = None) -> None:
    """Undo of a step closed with no answer of its own: it waits for the person again, as it was, with the steps that
    went with it, asked from now."""
    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        change = tx.get("changeset", changeset_id)
        outcomes = change.data["ops"] if change is not None else []
        if not 0 <= index < len(outcomes) or not outcomes[index].get("lapsed"):
            raise StoreError("that item isn't a question that was closed")
        first = outcomes[index]["lapsed"].get("with")
        first = index if first is None else first
        for outcome in outcomes:
            lapsed = outcome.get("lapsed")
            if lapsed and (outcome["index"] == first or lapsed.get("with") == first):
                outcome.pop("lapsed")
                outcome.update(status="held", reason=lapsed.get("reason"), asked_at=now.isoformat())
        tx.update("changeset", changeset_id, {"ops": outcomes, "status": "held"}, _PM, read_version=change.version)
