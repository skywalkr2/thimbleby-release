"""A question about a proposed change stays until it is answered (design 6.7, "Act, or ask one thing"): the person says
yes or no, puts it off, or a later input settles it. Until then nothing is applied and what the person had stands.

What closes a step that would wait, with no answer to this one, is kept here. The same words never ask the same thing a
second time, whichever message carries them, once the person said no (`settled_before`) or while they are still being
asked. What the person types anew asks anew, and Undo of the no asks again. Someone a message names whom the person
never wrote to isn't asked about at all (`NOT_WRITTEN`). A question about an item that ended, or about something changed
since it was asked, is settled (`settle`): a yes to it could do nothing. So is one about what a word means, once the
word is in use, when it only explains the word. Each is kept on the step (`lapsed`, a name an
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
#: What the assistant did says of a step from an older message about something a newer one already said.
SAID_EARLIER = "A newer message already says otherwise, so I left it as it is"
#: What the assistant did says of a change to a calendar entry whose day was over before it would have been asked.
DAY_OVER = "Its day was already over, so I left it as it was"
#: Why someone a message names isn't added to the people on file: nobody is asked about people they never wrote to.
NOT_WRITTEN = "You haven't written to them, so I didn't add them to People"
#: Why a new person whose name is a business's is not one of the person's people.
A_BUSINESS = "This is a business, so I didn't add it to People"
#: Why somebody the person took out of the people the assistant added is not added again.
TAKEN_OUT = "You took them out of People, so I didn't add them again"
#: The reasons a new person an input names is left out for, with nobody asked.
NOT_ADDED = frozenset({NOT_WRITTEN, A_BUSINESS, TAKEN_OUT})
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


#: The steps that change an entry already on the calendar, and the field that names it.
_CHANGES_AN_ENTRY = {"event.set": "id", "event.cancel": "id", "event.guests": "id", "agenda.add": "event"}


def day_over(view: Any, cfg: Any, op: dict[str, Any], now: datetime) -> bool:
    """Whether a step would change a calendar entry whose day is over, and leave it on a day that is over, so there is
    nothing to ask. Not for an entry that repeats, nor one an open to-do is tied to, whose work still waits."""
    found = view.get("event", op.get(_CHANGES_AN_ENTRY.get(str(op.get("op")), "")) or "")
    if found is None or found.data.get("repeat"):
        return False
    here = zone_of(cfg)
    last = maybe_day(found.data.get("end") or found.data.get("start"), here)
    days = [last, *(maybe_day(op[k], here) for k in ("start", "end") if op.get(k))]
    if any(day is None or day >= now.astimezone(here).date() for day in days):
        return False
    tied = (a for a in view.shared_having("action", ("event",)) if a.data.get("event") == found.id)
    return not any(a.data.get("status") not in _ENDED["action"][1] for a in tied)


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


#: The check that asks about an ending whose sender wrote about the to-do again later.
HEARD_SINCE = "ending-heard-since"


def old_ending_declined(view: Any, outcome: dict[str, Any], request: str | None) -> str | None:
    """`SAID_NO` for an ending an old message tells of, asked about only because its sender wrote again later, when the
    person already said no to the same ending from another old message of that sender: they knew what came after it.
    An ending asked about for another reason too is asked."""
    from engine import older_news

    def only_old(step: dict[str, Any]) -> bool:
        holds = [p.get("check") for p in step.get("problems") or [] if p.get("severity") == "hold"]
        return bool(holds) and set(holds) == {HEARD_SINCE}

    op = outcome.get("op") or {}
    if outcome.get("status") != "held" or not op.get("id") or not only_old(outcome):
        return None
    asked = view.get("request", request) if request else None
    source = asked.data.get("source") if asked is not None else None
    for change in view.shared_mentioning("changeset", DECLINED_REASON):
        other = view.get("request", change.data.get("request") or "")
        for step in change.data.get("ops") or []:
            does = step.get("op") or {}
            if (
                step.get("reason") == DECLINED_REASON
                and (does.get("op"), does.get("id")) == (op.get("op"), op["id"])
                and only_old(step)
                and other is not None
                and older_news.one_correspondent(view, source, other.data.get("source"))
            ):
                return SAID_NO
    return None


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


def asks_a_word(outcome: dict[str, Any]) -> bool:
    """Whether a step waits for a yes to what a word means, and for nothing else: one that goes with another step of
    its answer waits for that."""
    op = outcome.get("op") or {}
    other = outcome.get("question") or outcome.get("waits_for") is not None or referenced(op)
    return outcome.get("status") == "held" and op.get("op") == "glossary.add" and not other


def asked_back(view: Any, change: Any, outcome: dict[str, Any]) -> bool:
    """Whether the person took back that this step was closed, so it waits because they want it to."""
    return bool(outcome.get("asked_at")) and any(
        row["op"] == _PM.op for row in view.ledger(kind="changeset", record_id=change.id)
    )


def word_known(view: Any, cfg: Any, change: Any, outcome: dict[str, Any]) -> bool:
    """Whether the word a held step explains is in use, whichever message taught it, over the same work and sides, and
    the step does no more than explain it. One that would grant power is still the person's to answer, and so is one
    asked because it says something else than what is in use. A question an Undo asked again stays until the word comes
    into use anew."""
    from engine import addresses, knowledge, learning_effects, proposals

    if any(p.get("check") == knowledge.KNOWN_OTHERWISE for p in outcome.get("problems") or []):
        return False
    op = outcome["op"]
    source = view.get("request", change.data.get("request") or "")
    cited = source.data.get("source") if source is not None else None
    says = {"text": op.get("text"), "term": op.get("term"), "meaning": op.get("meaning")}
    data = {
        **says,
        "applies_to": op.get("applies_to") or {},
        "project": op.get("project"),
        "evidence": {"source": cited, "request": change.data.get("request")},
    }
    reads = {"assistant": cfg.workspace.assistant_name, "postal": addresses.address_patterns(cfg.language)}
    if learning_effects.effect("glossary_entry", says, **reads) != learning_effects.DESCRIBES:
        return False
    known = proposals.duplicate_of(view, "glossary_entry", data, cfg=cfg)
    if known is None or known.data.get("status") != "active":
        return False
    again = outcome.get("asked_at")
    came = [e["at"] for e in view.ledger(kind="glossary_entry", record_id=known.id, fields=("status",))]
    return not again or bool(came) and max(came) > again


def _is_settled(view: Any, cfg: Any, change: Any, outcome: dict[str, Any]) -> bool:
    """Whether something newer settled what a held step asks: the to-do, question or entry it is about is gone or
    ended, the field it would set has another value than when it was asked, or the word it explains is in use."""
    if asks_a_word(outcome):
        return cfg is not None and word_known(view, cfg, change, outcome)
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
    if _asks_old_news(view, change, op) and not outcome.get("asked_at"):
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


def _asks_old_news(view: Any, change: Any, op: dict[str, Any]) -> bool:
    """Whether a newer message has since said something about what the step would change (`engine.older_news`)."""
    from engine import older_news

    request = view.get("request", change.data.get("request") or "")
    return request is not None and older_news.newer(view, op, request.data.get("source")) is not None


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
            if outcome["index"] not in over and _is_settled(view, store.plugins.cfg, change, outcome):
                over[outcome["index"]] = None
                over |= {i: outcome["index"] for i in _with_it(outcomes, outcome["index"]) if i not in over}
        if not over:
            continue
        with store.transaction() as tx:
            current = tx.get("changeset", change.id)
            if current is None or current.version != change.version:
                continue  # answered this moment: the next look sees it as it is now
            close(tx, current, over, now, _SETTLES)
            closed += [(change.id, o["index"]) for o in outcomes if o["index"] in over]
    return closed


def close(tx: Any, change: Any, over: dict[int, int | None], now: datetime, w: WriteContext) -> None:
    """Close steps of a change as settled: `over` is each one's place, with the place of the step it went with."""
    for outcome in change.data["ops"]:
        if (index := outcome["index"]) in over:
            outcome["lapsed"] = {"at": now.isoformat(), "reason": outcome.get("reason"), "with": over[index]}
            outcome.update(status="undone", reason=SETTLED)
    still = "held" if any(o["status"] == "held" for o in change.data["ops"]) else "applied"
    tx.update("changeset", change.id, {"ops": change.data["ops"], "status": still}, w, read_version=change.version)


# ---- how a step was closed, and its Undo -----------------------------------------------------------------------------


def how_closed(outcome: dict[str, Any]) -> str | None:
    """How a step with no answer of its own is over: `said_no` when the person said no to the same words before,
    `not_added` for someone who isn't one of the person's people (`NOT_ADDED`), `asked` when the same words already ask
    it in another message,
    `settled` when something newer settled it, or the day it was about was over,
    `earlier` when an older message said it and a newer one already said otherwise,
    `no_answer` for one an earlier version closed because nobody answered it. None for any other step."""
    if not outcome.get("lapsed"):
        return None
    return {
        SAID_NO: "said_no",
        **dict.fromkeys(NOT_ADDED, "not_added"),
        ASKED: "asked",
        SETTLED: "settled",
        DAY_OVER: "settled",
    }.get(str(outcome.get("reason")), "earlier" if outcome.get("reason") == SAID_EARLIER else "no_answer")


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
