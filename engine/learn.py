"""Learning from corrections (design 6.22): one request per correction, a packet that shows what was corrected, and
the closing steps.

A correction is a `signal` record. Each one the person made while writing something (a send back with a note, an
answer to the assistant's question) queues a learning request at once; each silent one (an undo, an edited message, a
change pulled back) queues one that waits for the next batch, with a time that says so. A request names its signal in
`about`, goes through the normal request path (estimate, go, budgets), and asks for at most one proposal. What it
proposes is a proposal like any other: it changes nothing until the person keeps it.

A dismissal of a suggestion line ("Not now", "Leave it") is not a correction of anything the assistant made, so it
queues no learning request; it teaches the attention budget by rules instead (`engine.attention_learning`).

Netting: a correction the person undid within its undo time doesn't teach. Signals stay as they are; the learning for
one is cancelled before it runs, or its result is undone after.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from engine import provenance
from engine.id_words import ID
from engine.language_words import language_words
from engine.local_day import day_of, zone_of
from engine.ops import ChangesetIn
from engine.records import REGISTRY, MailReach, RunKnowledge
from engine.storage import WriteContext
from engine.untrusted import neutralize

TASK = "learn-correction"
LEARNING_TASKS = (TASK,)
#: Corrections the person wrote something for: looked at when they happen, while the person is still looking.
AT_ONCE = ("sent_back", "routed", "answered_assistant", "change_requested", "missed")
#: Corrections made without writing anything: looked at in the next batch. `edited` is the person's own direct edit of
#: something the assistant set.
SILENT = (
    "undone",
    "pulled_back",
    "draft_edited",
    "dropped",
    "reworded",
    "held_declined",
    "edited",
    "no_reply_needed",
    "not_needed",
)
TEACHES = AT_ONCE + SILENT

_ENGINE = WriteContext(actor="engine", trust="trusted", op="learn.queue")
_NETTED = WriteContext(actor="engine", trust="trusted", op="learn.net")
_DONE = WriteContext(actor="engine", trust="trusted", op="learn.finish")

NETTED_WAITING = "Not learned from: the correction was undone."
CUT = "(cut: the rest isn't shown)"

#: What each kind of correction means, in words for the packet.
#: The ops that end a promise; a declined hold of one of them teaches what ends a promise, not whose it was.
ENDING_OPS = ("action.close", "action.drop", "action.part")
DECLINED_ENDING = (
    "The person kept open a to-do the assistant had held to end: the words it quoted did not end it, or not that way "
    '(a "closed" with no delivery is neither done nor called off, and the person is asked which). Teach what does '
    "and does not end a promise in words like these, never relevance or routing."
)

KIND_WORDS = {
    "sent_back": "The person sent the assistant's work back with a note.",
    "undone": "The person undid some or all of the assistant's work (the ops marked undone).",
    "pulled_back": "The person pulled back a change that the assistant, or a rule, had closed or set aside by itself: "
    "what they did is in the line below, in the app's own words. What they did tells the direction of the lesson: "
    "teach that this kind of item is work (to track, to make a to-do of), never the reverse, and never that it "
    "should have been set aside.",
    "draft_edited": "The person edited the assistant's draft before using it; the note is the text as they used it.",
    "routed": "The person answered the assistant's question about who someone is or who owns something.",
    "answered_assistant": "The person answered a question the assistant asked them; the note is their answer.",
    "dropped": "The person dropped a question or an action: it is no longer needed. That is not a mistake of the "
    "assistant's by itself, so it teaches nothing unless the note, the person's own reason, gives a reason that holds "
    'beyond this item; then the lesson is about that reason, never "don\'t file this". A note that says why such '
    "work ends (it is covered elsewhere, called off, done by someone else) or that it should have ended earlier is "
    "such a reason: propose the narrow lesson of what words end it and how.",
    "reworded": "The person reworded a question the assistant filed; the note is the new wording.",
    "held_declined": "The person declined a change the assistant had held for them: it was not theirs, or not a "
    "promise, so that change was the mistake. The note below names the change they declined, not what they want; "
    "teach relevance or routing: find in the input whose it was, or why it was not a promise.",
    "edited": "The person changed a field the assistant had set.",
    "no_reply_needed": "The person said no reply was owed for a message the assistant added a reply for.",
    "not_needed": "The person said they don't need a reminder of a day the assistant recorded: the note, in the app's "
    "own words, names the kind of day, who told of it and what it was. Recording it was right; being reminded was not "
    "for them. Teach only about that sender and that kind of day, naming both (such a day from that sender is recorded "
    "without a reminder), with lesson.add. Never that a kind of day needs no reminder whoever tells of it, and nothing "
    "when the note names no sender. Such a lesson is for days a business or a service sends as a matter of course: a "
    "renewal, a bill, a warranty, an offer. When the message is one person writing to the user themselves, the day was "
    'that one matter\'s: teach nothing, with an empty "ops" list, since the user would miss the next thing that '
    "person asks for.",
    "missed": "The person said the assistant missed something: it failed to find it. The note is their sentence, and "
    "no run is named; teach what to look for and where, or ask.",
}


#: The kinds of correction whose note is the app's own record of what the person did, not words they wrote.
APP_NOTE_KINDS = ("pulled_back", "set_aside", "undone", "not_needed")
#: The kinds of correction whose note is the app's record of each field's old and new value. What the person typed into
#: a field may be in it, so its words can be quoted; its form ("project: was …, now …") and its ids never are.
MOVED_NOTE_KINDS = ("edited", "reworded")
_MOVED = re.compile(
    r"\b[a-z_]+: (?:was|now) |\bwas (?:none\b|['\"\[{])|\bnow (?:none\b|['\"\[{])"
    # A number, a day or a yes or no stands there without quotation marks.
    r"|\bwas (?:[\d.:t+-]+|true|false), now\b|\bwas [^,]*, now (?:[\d.:t+-]+|true|false)(?![\w%])",
)
#: The kinds of correction whose note is what the person wrote.
_THEIR_NOTE_KINDS = ("sent_back", "draft_edited", "answered_assistant", "missed", "dropped")


def _plain(text: Any) -> str:
    return " ".join(str(text or "").casefold().split())


def app_words(reader: Any, signal: Mapping[str, Any]) -> list[str]:
    """The app's own words about a correction: its record of what the person did, and the reasons it gave for setting
    a message aside or closing a change by itself. They are never a source for a lesson."""
    found: list[str] = []
    if signal.get("kind") in APP_NOTE_KINDS and signal.get("note"):
        found.append(str(signal["note"]))
    for ref in signal.get("refs") or []:
        kind = kind_of_id(REGISTRY, ref)
        record = reader.get(kind, ref) if kind in ("request", "snapshot") else None
        if record is None:
            continue
        for mark in (record.data.get("set_aside"), record.data.get("auto_closed")):
            if isinstance(mark, Mapping) and mark.get("reason"):
                found.append(str(mark["reason"]))
        waiting = str(record.data.get("waiting") or "")
        if waiting.startswith(("Set aside:", "Closed by")):
            found.append(waiting.partition(":")[2].strip())
    return [w for w in found if w.strip()]


def evidence_is_app_words(reader: Any, request_data: Mapping[str, Any], op: Any) -> str | None:
    """Why a learning answer's evidence can't stand, or None: the words it quotes are the app's own (its reason for
    setting a message aside, its record of what the person did), which no lesson rests on."""
    quote = getattr(getattr(op, "evidence", None), "quote", None)
    signal = reader.get("signal", signal_of(request_data) or "")
    if not quote or signal is None:
        return None
    said = _plain(quote)
    moved = signal.data.get("kind") in MOVED_NOTE_KINDS and said in _plain(signal.data.get("note"))
    if (moved and (_MOVED.search(said) or any(kind_of_id(REGISTRY, i) for i in ID.findall(quote)))) or any(
        said and said in _plain(words) for words in app_words(reader, signal.data)
    ):
        return (
            "the quote is the app's own wording about the correction, not the person's words or the message's: "
            "quote the person's note or the message, or leave the evidence out"
        )
    return None


def quotes_the_person(reader: Any, data: Mapping[str, Any]) -> bool:
    """Whether the words an entry rests on are ones the person typed: in the entry they wrote themselves, or in what
    they wrote with the correction it was learned from. Words they pasted there are somebody's they brought."""
    evidence = data.get("evidence") or {}
    said = _plain(evidence.get("quote"))
    if not said:
        return False
    if data.get("origin") == "person":
        return True
    theirs = (*_THEIR_NOTE_KINDS, "change_requested")
    for ref in (evidence.get("signal"), data.get("signal")):
        signal = reader.get("signal", ref) if ref else None
        typed = signal is not None and signal.data["kind"] in theirs and not signal.data.get("pasted")
        if typed and said in _plain(signal.data.get("note")):
            return True
    return False


def is_learning(task: str | None) -> bool:
    """Whether a task kind is one of the kinds of learning from a correction."""
    return task in LEARNING_TASKS


def signal_of(request: Mapping[str, Any]) -> str | None:
    """The signal a learning request learns from, as it names it in `about`."""
    about = request.get("about") or {}
    return about.get("id") if is_learning(request.get("task")) and about.get("kind") == "signal" else None


def _when(value: Any) -> datetime:
    when = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def kind_of_id(records: Mapping[str, Any], record_id: str) -> str | None:
    """The record kind an id belongs to, from its prefix; None when no kind has it."""
    prefix, _, number = record_id.rpartition("-")
    if not number.isdigit():
        return None
    return next((kind for kind, model in records.items() if getattr(model, "prefix", None) == prefix), None)


def _number(record_id: str) -> int:
    tail = record_id.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def learn_request(reader: Any, signal_id: str) -> Any | None:
    """The learning request for a signal, in any state; each correction has at most one."""
    return next((r for r in reader.list("request") if signal_of(r.data) == signal_id), None)


def next_batch(now: datetime, every_minutes: int) -> datetime:
    """The next moment a batch of silent corrections is looked at: the next multiple of `every_minutes` since the
    start of the day. Corrections made in the same window wait for the same moment, and so run together."""
    now = _when(now)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    done = int((now - start).total_seconds() // 60) // every_minutes
    return start + timedelta(minutes=(done + 1) * every_minutes)


def _names_set_aside(reader: Any, signal: Mapping[str, Any]) -> bool:
    """Whether the correction is about mail that is set aside as not work, which learning never reads."""
    from engine.set_aside import is_set_aside

    for ref in signal.get("refs") or []:
        kind = kind_of_id(REGISTRY, ref)
        found = reader.get(kind, ref) if kind in ("request", "snapshot") else None
        if found is not None and is_set_aside(found):
            return True
    return False


#: The answer a "who is this?" question keeps when the person left the name as it is written.
def from_pasted(reader: Any, request: Mapping[str, Any]) -> bool:
    """Whether a learning request learns from words the person pasted and sent as theirs."""
    found = reader.get("signal", signal_of(request) or "")
    return found is not None and bool(found.data.get("pasted"))


NAME_LEFT = "left as written"


def _name_left(reader: Any, signal: Mapping[str, Any]) -> bool:
    """Whether the person answered who a name is by leaving it as it is written: that says nothing about who it is."""
    if signal["kind"] != "routed":
        return False
    asked = [q for r in signal.get("refs") or [] if (q := reader.get("question", r)) is not None]
    return any(q.data.get("answer") == NAME_LEFT for q in asked)


def record(tx: Any, cfg: Any, data: dict[str, Any], write: Any, now: datetime | str) -> str:
    """Write a correction's signal and queue what the assistant learns from it, in the same transaction. Every signal is
    written through here, so no correction is recorded without its learning."""
    signal_id = tx.create("signal", data, write).id
    on_signal(tx, cfg, signal_id, _when(now))
    return signal_id


#: The fields whose edit by the person corrects the assistant, by record kind; others (a status, a note) are their own.
EDITED_FIELDS = {
    "action": ("text", "due", "owners", "project", "promised_to", "basis"),
    "question": ("title", "text", "to", "matters_for", "projects"),
    "fact": ("key", "value", "as_of", "project"),
    "event": ("title", "start", "end", "project", "delivery"),
    "note": ("project",),
    "act": ("parts",),
}


def record_edits(tx: Any, cfg: Any, now: datetime | str) -> list[str]:
    """Record one `edited` signal per record the person edited in this transaction, for the fields the assistant had
    set, naming the change and run that set them; a record a signal already names here is left alone. Returns the
    signals' ids. A change marked to write one signal (a group the person sorted in one step) writes one naming every
    record, so it is one correction and one learning; one marked to write none (the assistant's own offer taken as it
    stands) writes none."""
    mode = getattr(tx, "edit_signals", "each")
    if mode == "none":
        tx.person_edits = []
        return []
    by_record: dict[tuple[str, str], list[tuple[str, Any, Any, str | None]]] = {}
    for kind, record_id, field, before, after, changeset in tx.person_edits:
        if field in EDITED_FIELDS.get(kind, ()) and record_id not in tx.signalled:
            by_record.setdefault((kind, record_id), []).append((field, before, after, changeset))
    tx.person_edits = []
    made = []
    if mode == "one" and len(by_record) > 1:
        every = [f for fields in by_record.values() for f in fields]
        changeset = next((c for *_, c in reversed(every) if c), None)
        cs = tx.get("changeset", changeset) if changeset else None
        moved = sorted({f"{field}: now {after!r}" for field, _before, after, _ in every})
        data = {
            "kind": "edited",
            "refs": [record_id for _kind, record_id in by_record],
            "changeset": changeset,
            "run": cs.data.get("run") if cs is not None else None,
            "note": f"{len(by_record)} items in one step; " + "; ".join(moved),
            "at": _when(now).isoformat(),
        }
        return [record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op="edited"), now)]
    for (_kind, record_id), fields in by_record.items():
        changeset = next((c for *_, c in reversed(fields) if c), None)
        cs = tx.get("changeset", changeset) if changeset else None
        note = "; ".join(f"{field}: was {before!r}, now {after!r}" for field, before, after, _ in fields)
        data = {
            "kind": "edited",
            "refs": [record_id],
            "changeset": changeset,
            "run": cs.data.get("run") if cs is not None else None,
            "note": note,
            "at": _when(now).isoformat(),
        }
        made.append(record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op="edited"), now))
    return made


def on_signal(tx: Any, cfg: Any, signal_id: str, now: datetime) -> str | None:
    """Queue the learning for a correction that was just recorded, inside the transaction that recorded it. One that
    needs no wait is queued to run now. A silent one is queued with the time of the next batch as the reason it
    waits. Nothing is queued when learning is off, for a kind of signal that doesn't teach, for one already queued,
    for one whose own answer already recorded what it teaches (one correction, one piece of learning), or for mail set
    aside as not work, or for a drop with no reason. Returns the request id."""
    knowledge = cfg.dispatch.knowledge
    found = tx.get("signal", signal_id)
    if not knowledge.learn or found is None or found.data["kind"] not in TEACHES or found.data.get("learned"):
        return None
    if learn_request(tx, signal_id) is not None or _names_set_aside(tx, found.data) or _name_left(tx, found.data):
        return None
    if found.data["kind"] == "dropped" and not (found.data.get("note") or "").strip():
        return None  # a drop with no reason of the person's own says nothing to learn from
    if found.data["kind"] == "not_needed" and not _senders(tx, found.data):
        return None  # with no sender to hold it to, a lesson would reach every reminder of its kind
    data: dict[str, Any] = {
        "task": TASK,
        "about": {"kind": "signal", "id": signal_id},
        "origin": "schedule",
        "state": "queued",
        "waiting": "With the assistant, starting now",
        "created_at": _when(now).isoformat(),
    }
    if found.data["kind"] not in AT_ONCE:
        from engine.ai.pauses import when_text

        until = next_batch(now, knowledge.learn_every_minutes)
        data["waiting"] = f"Learning from this correction with the next batch, at {when_text(cfg, until, now)}."
        data["cause"] = {"kind": "retry", "until": until.isoformat()}
    return tx.create("request", data, _ENGINE).id


def corrected_task(reader: Any, signal: Mapping[str, Any]) -> str | None:
    """The kind of work a correction is about (the task of the request whose work was corrected), when it is known."""
    _, original = _original(reader, signal)
    return original.data.get("task") if original is not None else None


def _correction_projects(reader: Any, signal: Mapping[str, Any]) -> set[str]:
    """The projects a correction touches: those of the work corrected (the project it was handed in to, its source's,
    its changeset's ops and the records it is about) and those the person's own words name, by id or by name."""
    found: set[str] = set()
    changeset, original = _original(reader, signal)
    if changeset is not None:
        for entry in changeset.data.get("ops", []):
            op = entry.get("op") if isinstance(entry.get("op"), dict) else entry
            if isinstance(op.get("project"), str):
                found.add(op["project"])
    if original is not None:
        if isinstance(original.data.get("project"), str):
            found.add(original.data["project"])
        source = reader.get("source", original.data["source"]) if original.data.get("source") else None
        if source is not None:
            found |= {p for p in source.data.get("projects") or [] if isinstance(p, str)}
    for ref in signal.get("refs") or []:
        kind = kind_of_id(REGISTRY, ref)
        record = reader.get(kind, ref) if kind else None
        if record is not None and isinstance(record.data.get("project"), str):
            found.add(record.data["project"])
    note = (signal.get("note") or "").casefold()
    for project in reader.list("project") if note else []:
        names = [project.id, project.data.get("name") or "", *(project.data.get("aliases") or [])]
        if any(n and re.search(rf"(?<!\w){re.escape(n.casefold())}(?!\w)", note) for n in names):
            found.add(project.id)
    return found


def reach_misses_correction(reader: Any, request_data: Mapping[str, Any], op: Any) -> str | None:
    """Why a learning answer's entry can't stand as it reaches, or None: an entry that names kinds of work must include
    the one corrected, or it would never reach the work it is meant to change; and an entry limited to projects may
    name only projects the correction touches (the work's own, or one the person named), or a lesson about something
    filed nowhere would be kept for a project it never came from and miss the work it is about."""
    reach = getattr(op, "applies_to", None)
    signal = reader.get("signal", signal_of(request_data) or "")
    if signal is not None and signal.data["kind"] == "not_needed" and getattr(op, "op", None) != "question.add":
        said = _plain(f"{getattr(op, 'text', None) or ''} {getattr(op, 'guard', None) or ''}")
        senders = _senders(reader, signal.data)
        if getattr(op, "op", None) != "lesson.add" or not any(_plain(name) in said for name in senders):
            return (
                "the person put away one sender's reminder, which says nothing about anyone else's: propose one "
                f"lesson.add that names the sender ({', '.join(sorted(senders))}) and the kind of day, or nothing"
            )
    if reach is None or signal is None:
        return None
    projects = list(getattr(reach, "projects", None) or [])
    if projects:
        allowed = _correction_projects(reader, signal.data) | set(getattr(op, "placed", None) or [])
        stray = [p for p in projects if p not in allowed]
        if stray:
            where = ", ".join(sorted(allowed)) if allowed else "no project"
            return (
                f"applies_to.projects names {', '.join(stray)}, but the corrected work belongs to {where} and the "
                "person named no other: name only those, or leave projects out so it reaches the work it came from"
            )
    if not reach.task_kinds:
        return None
    corrected = corrected_task(reader, signal.data)
    if corrected is None:
        return (
            "no run of the assistant made the corrected work, so name no kinds of work: leave applies_to.task_kinds "
            "empty so it reaches every kind of work"
        )
    if corrected in reach.task_kinds:
        return None
    return (
        f'this comes from a correction of "{corrected}" work, so applies_to.task_kinds must include "{corrected}" '
        "(or be left empty); as written it would never reach the work it is meant to change"
    )


def _senders(reader: Any, signal: Mapping[str, Any]) -> set[str]:
    """The names of who sent the messages that the facts a correction is about came from."""
    from engine import filing

    facts = [f for r in signal.get("refs") or [] if (f := reader.get("fact", r)) is not None]
    return {name for f in facts if (name := filing.sender_name_of(reader, f.data))}


def _original(reader: Any, signal: Mapping[str, Any]) -> tuple[Any | None, Any | None]:
    """The changeset a correction is about and the request that asked for it, when there are any: from the signal's
    changeset, else from a request it names."""
    changeset = reader.get("changeset", signal["changeset"]) if signal.get("changeset") else None
    if changeset is not None:
        return changeset, reader.get("request", changeset.data["request"])
    for ref in signal.get("refs") or []:
        if kind_of_id(REGISTRY, ref) == "request":
            request = reader.get("request", ref)
            if request is not None:
                done = reader.get("changeset", request.data["changeset"]) if request.data.get("changeset") else None
                return done, request
    return None, None


def original_of(reader: Any, signal: Mapping[str, Any]) -> Any | None:
    """The request whose work a correction is about, when there is one."""
    return _original(reader, signal)[1]


#: What a correction may name that is not a thing it is about: the work itself, and who was picked.
_NOT_ITEMS = ("changeset", "signal", "request", "run", "person")


def named_records(reader: Any, signal: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The records a correction names, as (kind, id): those it is about; for one about a change of the assistant's, the
    records of the items the person sent back or undid, else every record that change touched."""
    for ids in (signal.get("refs") or [], signal.get("corrected") or []):
        found = [(kind, i) for i in ids if (kind := kind_of_id(reader.models, i)) and kind not in _NOT_ITEMS]
        if found:
            return found
    changeset, _ = _original(reader, signal)
    outcomes = changeset.data["ops"] if changeset is not None else []
    return list(dict.fromkeys((r["kind"], r["id"]) for o in outcomes for r in o.get("records") or []))


def skip_reason(store: Any, cfg: Any, request: Mapping[str, Any]) -> str | None:
    """Why a learning request has nothing to do any more, in plain words, or None: learning is off, the correction is
    gone, the work it was about keeps its own lessons, or it was about mail set aside as not work."""
    from engine.learning import request_learns

    if not cfg.dispatch.knowledge.learn:
        return "Learning from corrections is switched off."
    view = store.read()
    signal = view.get("signal", signal_of(request) or "")
    if signal is None:
        return "The correction this was for is gone."
    _, original = _original(view, signal.data)
    if original is not None and not request_learns(store, original.data):
        return "That work keeps its own lessons, so nothing is learned from it here."
    if _names_set_aside(view, signal.data):
        return "Mail set aside as not work is never learned from."
    if signal.data.get("learned"):
        return "The person's own answer already recorded what this teaches."
    return None


def close(store: Any, request_id: str, why: str) -> None:
    """Finish a learning request that has nothing to do, saying why."""
    with store.transaction() as tx:
        _close_in(tx, request_id, why)


def _close_in(tx: Any, request_id: str, why: str) -> None:
    changes = {"state": "done", "waiting": why, "cause": None}
    current = tx.get("request", request_id)
    if current is not None and (current.data["state"], current.data.get("waiting")) != ("done", why):
        tx.update("request", request_id, changes, _NETTED, read_version=current.version)


def net_out(
    store: Any, kind: str, refs: list[str], *, at: Collection[Any] | None = None, every: bool = False
) -> list[str]:
    """The person undid the act that made the newest correction of this kind naming any of `refs` (all of them with
    `every`; and, when `at` is given, recorded at one of those times): it doesn't teach (`net_signal_in`). The signal
    itself is untouched. Returns the requests netted. An act whose Undo knows its own signal takes that one back
    instead (`engine.reversal`)."""
    times = {_when(a) for a in at} if at is not None else None
    named = [
        s
        for s in store.read().list("signal")
        if s.data["kind"] == kind
        and (set(refs) <= set(s.data.get("refs") or []) if every else set(s.data.get("refs") or []) & set(refs))
        and (times is None or _when(s.data["at"]) in times)
    ]
    if not named:
        return []
    with store.transaction() as tx:
        netted, after = net_signal_in(store, tx, max(named, key=lambda s: _number(s.id)).id)
    after()
    return netted


def net_signal_in(store: Any, tx: Any, signal_id: str) -> tuple[list[str], Callable[[], None]]:
    """A correction the person took back doesn't teach, inside a transaction the caller holds. Learning that hasn't run
    is cancelled. Learning that ran has its changeset undone, which takes back a proposal nobody has kept yet; a held
    change is refused. Returns the requests netted and what is left to do once the transaction has ended."""
    from engine.applier import undo_in

    def nothing() -> None:
        return None

    after: Callable[[], None] = nothing
    request = learn_request(tx, signal_id)
    if request is None or request.data.get("dismissed"):
        return [], after
    changeset = request.data.get("changeset")
    if changeset is None:
        if request.data["state"] == "done":
            return [], after
        _close_in(tx, request.id, NETTED_WAITING)
        return [request.id], after
    found = tx.get("changeset", changeset)
    if any(o["status"] == "applied" for o in found.data["ops"]):
        _, after = undo_in(store, tx, changeset)
        found = tx.get("changeset", changeset)
    held = [o for o in found.data["ops"] if o["status"] == "held"]
    for outcome in held:
        outcome["status"], outcome["reason"] = "refused", NETTED_WAITING
    if held:
        status = "applied" if any(o["status"] == "applied" for o in found.data["ops"]) else "rejected"
        tx.update(
            "changeset",
            changeset,
            {"ops": found.data["ops"], "status": status},
            _NETTED,
            read_version=found.version,
        )
    _close_in(tx, request.id, NETTED_WAITING)
    return [request.id], after


def link_signal(changeset: ChangesetIn, signal_id: str | None) -> ChangesetIn:
    """The answer with each lesson it adds tied to the correction it came from (or to none, without one), whatever the
    answer gave there: which correction a lesson comes from is the app's to say, never the answer's."""
    ops = [
        op.model_copy(update={"signal": signal_id}) if getattr(op, "op", None) == "lesson.add" else op
        for op in changeset.ops
    ]
    return changeset.model_copy(update={"ops": ops})


# ---- one correction of a message is about that message's sender ------------------------------------------------------


def says_work(reader: Any, signal: Mapping[str, Any]) -> bool | None:
    """Whether a correction says a message is work for the person (they made a to-do of what the assistant left, or
    brought it back) or is none (they took back the to-do it made of the message, or said nothing is owed). None for a
    correction about something else, such as an owner or a date."""
    kind = signal.get("kind")
    if kind in ("pulled_back", "missed"):
        return True
    if kind == "no_reply_needed":
        return False
    if kind == "held_declined":
        return None if str(signal.get("note") or "").split(":", 1)[0].strip() in ENDING_OPS else False
    changeset, _ = _original(reader, signal)
    outcomes = changeset.data["ops"] if changeset is not None else []
    if kind == "sent_back" and changeset is not None:
        return None if any(str((o.get("op") or {}).get("op", "")).startswith("action.") for o in outcomes) else True
    if kind == "undone":
        took_back = any((o.get("op") or {}).get("op") == "action.add" and o.get("status") == "undone" for o in outcomes)
        return False if took_back else None
    return None


def typed_words(reader: Any, signal: Mapping[str, Any]) -> str:
    """The person's own words about a correction: the note they wrote with it, or what they typed when they brought the
    message in. Never the app's record of what they did."""
    if signal.get("kind") in ("sent_back", "answered_assistant", "missed", "dropped"):
        return str(signal.get("note") or "")
    if signal.get("kind") == "pulled_back":
        original = original_of(reader, signal)
        return str((original.data.get("person_note") if original is not None else None) or "")
    return ""


def corrected_mail(reader: Any, cfg: Any, signal: Mapping[str, Any]) -> tuple[Any, str | None]:
    """The message a correction is about (`mail_reach.Mail`, empty when it isn't about one) and the source it was read
    from, when it was handed in."""
    from engine import mail_reach

    original = original_of(reader, signal)
    if original is not None and original.data.get("source"):
        return mail_reach.of_item(reader, cfg, original.data), original.data["source"]
    for ref in signal.get("refs") or []:
        kind = kind_of_id(REGISTRY, ref)
        if kind == "source":
            return mail_reach.of_item(reader, cfg, {"source": ref}), ref
        if kind == "snapshot" and (snapshot := reader.get("snapshot", ref)) is not None:
            return mail_reach.of_snapshot(reader, cfg, snapshot), None
    return mail_reach.Mail(), None


def _message_project(ws: Any, store: Any, cfg: Any, signal: Mapping[str, Any], source: str | None) -> str | None:
    """The one project a corrected message is about by its own words, when it is on the message's own side or on none:
    work about a project of another side is moved there by the person alone."""
    from engine import mail_project, sides
    from engine.intake import source_text
    from engine.knowledge_section import projects_named_in
    from engine.names import People

    if source is None or ws is None:
        return None
    view, people = store.read(), People(store, cfg)
    raw = source_text(ws, store, source)
    words = mail_project.own_words(raw)
    named = mail_project.named(view, cfg, people, words)
    original = original_of(view, signal)
    if named is None:
        found = projects_named_in(view, words, cfg)
        return found[0] if len(found) == 1 and sides.side_of_project(view, cfg, found[0]) is None else None
    if original is None:
        return None
    served, _ = provenance.request_sides(store, cfg, original.data)
    return named[0] if named[1] in served else None


def _agrees(view: Any, cfg: Any, named: str, signal_id: str, work: bool, mail: Any) -> Any | None:
    """The earlier lesson an answer says this correction agrees with, when it does: it is in use, was learned from
    another correction, of another sender's message, that says the same (work, or none), and is for the same sides."""
    from types import SimpleNamespace

    earlier = view.get("lesson", named)
    if earlier is None or earlier.data.get("status") != "active" or not mail.sender:
        return None
    theirs = (earlier.data.get("mail") or {}).get("sender")
    other = view.get("signal", earlier.data.get("signal") or "")
    if not theirs or theirs == mail.sender or other is None or other.id == signal_id:
        return None
    if says_work(view, other.data) is not work:
        return None
    if provenance.has_sides(view, cfg):

        def sides_of(signal: str, projects: list[str]) -> Any:
            asked = original_of(view, view.get("signal", signal).data)
            data = {
                "applies_to": {"scope": "projects", "projects": projects} if projects else {},
                "evidence": {"signal": signal, "request": asked.id if asked is not None else None},
            }
            return provenance.knowledge_sides(view, cfg, SimpleNamespace(data=data))

        if sides_of(signal_id, []) != sides_of(other.id, []):
            return None
    return earlier


def keep_to_message(ws: Any, store: Any, cfg: Any, changeset: ChangesetIn) -> ChangesetIn:
    """The answer with each lesson from a correction of a message kept to that message's sender and conversation, and
    filed on the one project the message is about (design 6.22). It is left for every such message only when the
    person's own words say so, or when an earlier correction of another sender's message agrees; what the answer says of
    either is checked here, and a claim that doesn't hold leaves the lesson for the one sender. Which mail a lesson is
    for is the app's to say, so it costs no fix round."""
    view = store.read()
    ops = [_kept_to(ws, store, cfg, view, op) if op.op == "lesson.add" else op for op in changeset.ops]
    return changeset.model_copy(update={"ops": ops})


def _kept_to(ws: Any, store: Any, cfg: Any, view: Any, op: Any) -> Any:
    signal = view.get("signal", op.signal) if op.signal else None
    apart = op.model_copy(update={"mail": None, "placed": [], "for_every": None, "instead_of": None})
    if signal is None:
        return apart
    mail, source = corrected_mail(view, cfg, signal.data)
    if not mail:
        return apart
    from engine import mail_reach, sides

    tops = set(sides.side_ids(view, cfg))
    own = {p for p in _correction_projects(view, signal.data) if p not in tops}
    named = None if own else _message_project(ws, store, cfg, signal.data, source)
    placed = [named] if named else []
    work = says_work(view, signal.data)
    if work is None:
        return apart.model_copy(update={"placed": placed})
    reach = op.applies_to
    quote = _plain(op.evidence.quote) if op.evidence is not None else ""
    typed = _plain(typed_words(view, signal.data))
    claim = _plain(op.for_every or "")
    # The words themselves, given where "words" was asked for, claim the same.
    if quote and quote in typed and (claim == "words" or (" " in claim and claim in typed)):
        return apart.model_copy(update={"placed": placed, "for_every": "words"})
    about = sorted(own) if len(own) == 1 else placed
    if about and not reach.projects:
        reach = reach.model_copy(update={"scope": "projects", "projects": about})
    earlier = _agrees(view, cfg, op.for_every, signal.id, work, mail) if op.for_every else None
    if earlier is None:
        # The kind of work is what would carry it to other senders' messages.
        whose = MailReach.model_validate(mail_reach.stored(mail))
        update = {"mail": whose, "applies_to": reach, "placed": placed, "kind_of_work": None}
        return apart.model_copy(update=update)
    theirs = (earlier.data.get("applies_to") or {}).get("projects") or []
    both = sorted({*reach.projects, *theirs}) if reach.projects and theirs else []
    reach = reach.model_copy(update={"scope": "projects" if both else "workspace", "projects": both})
    return apart.model_copy(update={"applies_to": reach, "placed": [*placed, *both], "for_every": earlier.id})


def another_senders(reader: Any, cfg: Any, request_data: Mapping[str, Any], op: Any) -> str | None:
    """Why a learning answer's change to a lesson can't stand, or None: the lesson is kept for another sender's mail,
    so this correction says nothing about it."""
    lesson = reader.get("lesson", op.id) if getattr(op, "op", None) == "lesson.update" else None
    reach = lesson.data.get("mail") if lesson is not None else None
    signal = reader.get("signal", signal_of(request_data) or "") if reach else None
    if signal is None:
        return None
    from engine import mail_reach

    mail, _ = corrected_mail(reader, cfg, signal.data)
    if mail_reach.covers(reach, (), mail):
        return None
    return (
        f"{op.id} is only for another sender's mail, so this correction doesn't change it: add a lesson for this one "
        f'with lesson.add, and when both corrections say the same of the same kind of message, give "for_every": '
        f'"{op.id}"'
    )


def sender_sets_the_rule(cfg: Any, reader: Any, request_data: Mapping[str, Any], op: Any) -> str | None:
    """Why a learning answer's evidence can't stand, or None: the words it quotes are the message's own on how such
    messages are to be treated ("treat every notice from us as a task"), which is what a sender wants, not what the
    person said. The words are the language list `mail_treatment_patterns`."""
    quote = getattr(getattr(op, "evidence", None), "quote", None)
    signal = reader.get("signal", signal_of(request_data) or "")
    if not quote or signal is None or _plain(quote) in _plain(typed_words(reader, signal.data)):
        return None
    if not any(re.search(p, quote, re.IGNORECASE) for p in language_words(cfg.language, "mail_treatment_patterns")):
        return None
    return (
        "the quote is the sender saying how such messages are to be treated, which teaches nothing: propose nothing "
        "from those words"
    )


def finish(store: Any, request_id: str, changeset_id: str) -> None:
    """A learning run was applied. Its proposal is on the knowledge screens, so the run itself needs no review: it is
    done, unless it holds a change that waits for the person (a lesson changed, a rule proposed), which stays in review
    so the decision shows on Today."""
    with store.transaction() as tx:
        found = tx.get("changeset", changeset_id)
        current = tx.get("request", request_id)
        if found is None or current is None or any(o["status"] == "held" for o in found.data["ops"]):
            return
        if not any(o["status"] == "applied" for o in found.data["ops"]):
            _note_nothing_learned(tx, current.data)
        tx.update("request", request_id, {"state": "done", "waiting": None}, _DONE, read_version=current.version)


def _note_nothing_learned(tx: Any, request_data: Mapping[str, Any]) -> None:
    """A learning run ended with nothing proposed: the correction keeps the version of the record it was about, so
    that record's row says nothing could be learned from it, until the record changes again."""
    signal_id = signal_of(request_data)
    signal = tx.get("signal", signal_id) if signal_id else None
    if signal is None or not signal.data.get("refs"):
        return
    ref = signal.data["refs"][0]
    kind = kind_of_id(REGISTRY, ref)
    about = tx.get(kind, ref) if kind else None
    if about is not None:
        tx.update("signal", signal.id, {"nothing_learned_at": about.version}, _DONE, read_version=signal.version)


def rule_in_report(cfg: Any, title: str, text: str) -> str | None:
    """The configured phrase that makes a draft report to the maintainers read as a standing rule for the assistant,
    or None."""
    words = f"{title} {text}".lower()
    for phrase in language_words(cfg.language, "rule_report_phrases"):
        if phrase.strip() and re.search(r"(?<![a-z])" + re.escape(phrase.lower()) + r"(?![a-z])", words):
            return phrase
    return None


# ---- the packet ------------------------------------------------------------------------------------------------------


def one_day_generalized(cfg: Any, reader: Any, request_data: Mapping[str, Any], op: Any) -> str | None:
    """Why a learning answer's entry makes a repeat of what the person said about one day, or None. A correction whose
    words name one particular day ("unavailable after 9 that Tuesday") and no repeat teaches nothing about every such
    day: an entry whose words say a day comes round ("on Tuesdays") is refused. The person's own words that say it
    repeats are left alone. Both kinds of words are the language lists `one_day_patterns` and
    `recurring_day_patterns`."""
    signal = reader.get("signal", signal_of(request_data) or "")
    note = (signal.data.get("note") or "") if signal is not None else ""
    entry = " ".join(str(getattr(op, name, None) or "") for name in ("text", "guard"))
    if not note.strip() or not entry.strip():
        return None
    one_day = language_words(cfg.language, "one_day_patterns")
    repeating = language_words(cfg.language, "recurring_day_patterns")
    if not any(re.search(p, note, re.IGNORECASE) for p in one_day) or any(
        re.search(p, note, re.IGNORECASE) for p in repeating
    ):
        return None
    if not any(re.search(p, entry, re.IGNORECASE) for p in repeating):
        return None
    return (
        "the person's words are about one particular day, not a day that comes round again: don't write a repeating "
        "pattern (every such weekday, each week) from them. Propose nothing, or the narrowest entry that keeps to that "
        "day"
    )


def _marked(text: str) -> str:
    """Text that can't close the marking it sits in."""
    return neutralize(text)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + f" {CUT}"


def _short(value: Any, limit: int = 300) -> Any:
    if isinstance(value, str):
        return _cut(value, limit)
    if isinstance(value, (list, dict)):
        return _cut(json.dumps(value, ensure_ascii=False), limit)
    return value


def _shown(store: Any, kind: str, record_id: str) -> dict[str, Any]:
    """A record as it is now, for the packet: its filled-in fields, long ones cut."""
    found = store.read().get(kind, record_id)
    if found is None:
        return {"kind": kind, "id": record_id, "gone": True}
    shown: dict[str, Any] = {"kind": kind, "id": record_id}
    shown.update({k: _short(v) for k, v in found.data.items() if v not in (None, "", [], {})})
    return shown


def _entry_text(store: Any, record_id: str) -> str:
    """One piece of knowledge a run was given, as its line says it now: the wording and whether it still guides."""
    kind = kind_of_id(store.plugins.records, record_id)
    found = store.read().get(kind, record_id) if kind else None
    if found is None:
        return f"- {record_id}: (no longer there)"
    data = found.data
    text = data.get("text") or " ".join(str(data.get(k, "")) for k in ("term", "meaning")).strip()
    status = data.get("status")
    return f"- {record_id}: {text}" + (f" (now {status})" if status not in (None, "active") else "")


def _record_ids(store: Any, signal: Mapping[str, Any], changeset: Any | None) -> list[tuple[str, str]]:
    """The records the corrected work touched, and those the correction names, once each."""
    found: list[tuple[str, str]] = []
    if changeset is not None:
        for outcome in changeset.data["ops"]:
            found += [(r["kind"], r["id"]) for r in outcome.get("records") or []]
    for ref in signal.get("refs") or []:
        kind = kind_of_id(store.plugins.records, ref)
        if kind is not None and kind not in ("changeset", "signal", "request", "run"):
            found.append((kind, ref))
    return list(dict.fromkeys(found))


def _hidden(view: Any, scope: Any, kind: str | None, record_id: str) -> bool:
    """Whether the correction's side hides a record, as it is or as it was before it was taken away."""
    record = view.get(kind, record_id, include_deleted=True) if scope is not None and kind else None
    return record is not None and scope.hides_record(record)


def _hides_op(view: Any, scope: Any, outcome: Mapping[str, Any]) -> bool:
    """Whether the correction's side hides one item of the change it is about: by the records it made or changed, else
    by the project it names or the record it was to change."""
    if scope is None:
        return False
    touched = [(r["kind"], r["id"]) for r in outcome.get("records") or []]
    if touched:
        return any(_hidden(view, scope, k, i) for k, i in touched)
    op = outcome.get("op") or {}
    if isinstance(op.get("project"), str):
        return scope.hides_project(op["project"])
    return isinstance(op.get("id"), str) and _hidden(view, scope, kind_of_id(view.models, op["id"]), op["id"])


def _from_elsewhere(view: Any, cfg: Any, scope: Any, source: str | None) -> bool:
    """Whether an input is known to have come in on a side the correction isn't on: a mail message whose work was filed
    with a project of another side. What it says stays there; of its work only what an item quotes is shown."""
    if scope is None or not source:
        return False
    found = provenance.sides_of_source(view, cfg, source)
    return bool(found) and not found <= scope.sides


def _quotes_alone(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """One item of a change as work on another side may see it: what kind of step it was, what became of it and the
    words it rests on, never the words the assistant wrote with the whole message in view."""
    op = outcome.get("op") or {}
    shown = {"op": op.get("op"), "quoted": (op.get("evidence") or {}).get("quote")}
    return {"index": outcome.get("index"), "op": {k: v for k, v in shown.items() if v}, "status": outcome.get("status")}


def _hides_input(store: Any, cfg: Any, scope: Any, request: Any, records: Iterable[tuple[str, str]]) -> bool:
    """Whether the correction's side hides what a request read: an input on a side outside it, or one whose work touched
    an item it hides. The input one of `records` was made from is theirs, unless it came in on another side."""
    if scope is None:
        return False
    view = store.read()
    source = request.data.get("source")
    if _from_elsewhere(view, cfg, scope, source):
        return True
    if source and any((r := view.get(k, i)) is not None and r.data.get("source") == source for k, i in records):
        return False
    changeset = view.get("changeset", request.data["changeset"]) if request.data.get("changeset") else None
    if changeset is not None and any(_hides_op(view, scope, o) for o in changeset.data["ops"]):
        return True
    found, unknown = provenance.request_sides(store, cfg, request.data)
    return not found <= scope.sides or (unknown and not scope.unplaced)


def _input_block(store: Any, ws: Any, request: Any, limit: int) -> str:
    """What an input said, as outside content with when it arrived, cut at `limit` characters; a note the person typed
    with it is theirs."""
    from engine.intake import source_text

    parts: list[str] = []
    source = store.read().get("source", request.data["source"]) if request.data.get("source") else None
    if source is not None:
        label = " ".join(str(source.data["title"]).split()).replace('"', "'")
        here = zone_of(getattr(getattr(store, "plugins", None), "cfg", None))
        received = day_of(_when(source.data["received_at"]), here).isoformat()
        text = _cut(source_text(ws, store, source.id), limit)
        tag = "note" if source.data["trust"] == "trusted" else "untrusted"
        parts.append(f'<{tag} source="{label}" received="{received}">\n{_marked(text)}\n</{tag}>')
    if request.data.get("note"):
        parts.append(f"<note>\n{request.data['note']}\n</note>")
    return "\n".join(parts)


def _later(
    store: Any, cfg: Any, since: datetime, touched: set[tuple[str, str]], original: Any | None
) -> list[tuple[datetime, Any]]:
    """The requests, oldest first, that were handed in after `since` and changed some of the same records: at most the
    configured number of the most recent. The input the work was made from (and its redo) isn't one, mail set aside as
    not work is left out, and so is learning itself."""
    from engine.set_aside import learnable_record

    view = store.read()
    found: list[tuple[datetime, Any]] = []
    # Only the changes made on the day of `since` or after it (with a margin for a stamp's zone) are read.
    first_day = (since.date() - timedelta(days=3)).isoformat()
    for changeset in view.made_since("changeset", first_day):
        request = learnable_record(view, "request", changeset.data["request"])
        created = _when(changeset.data["created_at"])
        if request is None or created <= since or not request.data.get("source"):
            continue
        if is_learning(request.data["task"]) or (
            original is not None and request.data["source"] == original.data.get("source")
        ):
            continue
        records = {(r["kind"], r["id"]) for o in changeset.data["ops"] for r in o.get("records") or []}
        if records & touched:
            found.append((created, request))
    found.sort(key=lambda pair: pair[0])
    most = cfg.dispatch.knowledge.learn_later_inputs
    return found[-most:] if most else []


def _repeat_block(store: Any, cfg: Any, signal: Mapping[str, Any]) -> str | None:
    """When the correction is an answer the person has now given twice to questions of one kind about one project, the
    block that says so and asks for the routing entry or rule the two answers imply (design 6.22). None otherwise."""
    from engine import repeat_answer
    from engine.names import PacketPeople
    from engine.origin import marked_name

    if signal["kind"] not in ("routed", "answered_assistant"):
        return None
    view = store.read()
    found = None
    for ref in signal.get("refs") or []:
        if kind_of_id(store.plugins.records, ref) == "question" and (found := repeat_answer.find(view, ref)):
            break
    if found is None:
        return None
    people = PacketPeople(store, cfg)
    answer = people.name(found.answer) if kind_of_id(store.plugins.records, found.answer) == "person" else found.answer
    project = view.get("project", found.project)
    titles = [f"- {q.data['title']}" for i in found.questions if (q := view.get("question", i)) is not None]
    return (
        "# The same answer again\n"
        f"The person has now given the same answer, {answer!r}, to {len(found.questions)} {found.kind} questions about "
        f"{marked_name(view, project, project.data['name']) if project else 'the same project'}:\n"
        f'<untrusted source="the questions">\n{_marked(chr(10).join(titles))}\n</untrusted>\n'
        "Make this correction's one proposal the routing entry or the standing rule the two answers imply, scoped to "
        "that project, so the question is not asked a third time."
    )


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for learning from one correction. Stable first: the instructions, the op reference, the practice for
    good lessons, the active rules and lessons, the people and the projects. Then the request: the item as it is now,
    what the assistant did, the correction, the knowledge the run was given, the input it read and the inputs that came
    after it. Everything that came from outside is marked, and a note the person wrote is theirs."""
    from engine import mail_reach
    from engine.ai.router import LEVELS
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.knowledge_section import all_guidance
    from engine.names import PacketPeople
    from engine.ops import reach_choices, reference_for
    from engine.packet import Packet, PacketRefused, _guidance, _people, _projects, _task
    from engine.packet_bound import Bound, Focus
    from engine.prompts import render
    from engine.set_aside import learnable_record

    view = store.read()
    signal = view.get("signal", signal_of(req.data) or "")
    if signal is None:
        raise PacketRefused("the correction this was for is gone")
    data = signal.data
    changeset, original = _original(view, data)
    limit = cfg.dispatch.knowledge.learn_input_chars

    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)

    made = day_of(_when(data["at"]), zone_of(cfg)).isoformat()
    parts = [
        f"Today is {today.isoformat()} ({today.strftime('%A')}).",
        f"This is correction {signal.id}, made on {made}.",
    ]
    if (corrected := corrected_task(view, data)) is not None:
        parts.append(
            f'The work corrected is the kind of work "{corrected}": a lesson that names kinds of work in '
            "applies_to.task_kinds includes it."
        )
    else:
        parts.append(
            "No run of the assistant made the work corrected, so a lesson leaves applies_to.task_kinds empty and "
            "reaches every kind of work."
        )

    # What the correction's own side hides stays out: the other items of a change about several sides, the words that
    # change was summed up in, and the input it was made from, which speaks of them too.
    scope = provenance.current()
    every = _record_ids(store, data, changeset)
    records = [(k, i) for k, i in every if not _hidden(view, scope, k, i)]
    outcomes = changeset.data["ops"] if changeset is not None else []
    kept_ops = [o for o in outcomes if not _hides_op(view, scope, o)]
    apart = len(kept_ops) < len(outcomes)
    items = [_shown(store, k, i) for k, i in records[:12]]
    now = json.dumps(items, ensure_ascii=False, indent=1) if items else "(no record)"
    parts.append(f'# The item as it is now\n<untrusted source="records">\n{_marked(now)}\n</untrusted>')

    did = "(not recorded)"
    elsewhere = original is not None and _from_elsewhere(view, cfg, scope, original.data.get("source"))
    if changeset is not None:
        ops = [{k: o[k] for k in ("index", "op", "status", "reason") if o.get(k) is not None} for o in kept_ops]
        summary = "(the rest of this change is about another side, so it is left out)" if apart else None
        if elsewhere:
            ops = [_quotes_alone(o) for o in kept_ops]
            summary = "(this came of a message on another side, so only the words each item quotes from it are shown)"
        did = json.dumps({"summary": summary or changeset.data["summary"], "ops": ops}, ensure_ascii=False, indent=1)
    parts.append(
        '# What the assistant did\n<untrusted source="the assistant\'s earlier answer">\n'
        f"{_marked(_cut(did, limit * 2))}\n</untrusted>"
    )

    note = data.get("note") or ""
    words = KIND_WORDS.get(data["kind"], "The person corrected the assistant's work.")
    if data["kind"] == "held_declined" and note.split(":", 1)[0].strip() in ENDING_OPS:
        words = DECLINED_ENDING
    correction = [words]
    if elsewhere and data["kind"] not in _THEIR_NOTE_KINDS:
        note = ""  # the app's own account of the change repeats what the assistant wrote
    if note and data["kind"] in _THEIR_NOTE_KINDS:
        correction.append(f"<note>\n{note}\n</note>")
    elif note and data["kind"] in APP_NOTE_KINDS:
        # The app's own record of what the person did: said plainly, and never a source to quote.
        correction.append(f"What the person did, in the app's words (never a source to quote): {_marked(note)}")
        if typed := typed_words(view, data).strip():
            correction.append(f"<note>\n{_marked(typed)}\n</note>")
    elif note:
        # A declined change's note is the change's own description, not words the person wrote.
        source = "the change they declined" if data["kind"] == "held_declined" else "the note"
        correction.append(f'<untrusted source="{source}">\n{_marked(_cut(note, limit))}\n</untrusted>')
        if data["kind"] in MOVED_NOTE_KINDS:
            correction.append(
                "That is the app's record of each field before and after. Quote only words the person typed into "
                'a field, never its "was" and "now", or an id; when they typed none, leave the evidence out.'
            )
    people = PacketPeople(store, cfg)
    named = [i for i in data.get("refs") or [] if kind_of_id(store.plugins.records, i) == "person"]
    if named:
        correction.append("The people it names: " + ", ".join(f"{people.name(p)} ({p})" for p in named) + ".")
    parts.append("# The correction\n" + "\n".join(correction))
    if says_work(view, data) is not None and (mail := corrected_mail(view, cfg, data)[0]):
        # A lesson's line says whose mail it is for in the same words, so the two can be compared.
        whose = mail_reach.line_words(mail_reach.stored(mail)).strip(" ()").removeprefix("only ")
        if elsewhere:  # who wrote is the message's, and it stays on its own side
            whose = "for mail from that message's sender"
        parts.append(
            f"# Whose message it was\nA lesson from this correction is {whose}: the app writes that itself, so don't "
            "name the sender in the lesson. It reaches every such message, whoever sends it, only through "
            '"for_every".'
        )
    if (repeat := _repeat_block(store, cfg, data)) is not None:
        parts.append(repeat)

    given_heading = "# What the assistant had been given from what it had learned\n"
    run = view.get("run", data["run"]) if data.get("run") else None
    if run is None:
        parts.append(given_heading + "Not recorded: no run made that work.")
    else:
        given = (run.data.get("knowledge") or {}).get("given", [])
        lines = [_entry_text(store, i) for i in given if not _hidden(view, scope, kind_of_id(view.models, i), i)]
        parts.append(given_heading + ("\n".join(lines) if lines else "Nothing: that run was given no lesson or rule."))

    level = "internal"
    if original is not None:
        level = _data_level(store, original.data)
        reads = not apart and not _hides_input(store, cfg, scope, original, records)
        learnable = reads and learnable_record(view, "request", original.id)
        block = _input_block(store, ws, original, limit) if learnable else ""
        if block:
            parts.append("# The input the assistant read\n" + block)
    baseline = changeset if changeset is not None else original
    if baseline is not None:
        later = [
            (at, r)
            for at, r in _later(store, cfg, _when(baseline.data["created_at"]), set(records), original)
            if not _hides_input(store, cfg, scope, r, ())
        ]
        blocks = [_input_block(store, ws, r, limit) for _, r in later]
        parts.append(
            "# Inputs that arrived after that work and are about the same items\n" + ("\n".join(blocks) or "None.")
        )
        for _, r in later:
            raised = _data_level(store, r.data)
            level = raised if LEVELS.index(raised) > LEVELS.index(level) else level

    request = "\n\n".join(parts)
    # The guidance and the people are chosen within their budgets by what the correction is about (design 6.6): every
    # rule, the recent corrections, and the lessons and people that match the correction, its item and its words.
    shown_projects = [i["project"] for i in items if isinstance(i.get("project"), str)]
    focus = Focus.of(
        {*named, *people.mentioned_in(f"{note}\n{now}\n{did}"), *(i for k, i in records if k == "person")},
        shown_projects,
        f"{note}\n{now}\n{did}",
    )
    bound = Bound(focus, cfg.dispatch.knowledge)
    guidance_text, guidance_ids, rule_ids = all_guidance(
        view, focus=focus, settings=cfg.dispatch.knowledge, today=today, record=bound.sections
    )
    stable = "\n\n".join(
        part
        for part in (
            "# Op reference\n" + reference_for(list(kind.ops), store.plugins.ops, reach=reach_choices(store.plugins)),
            "# Practice\n" + _guidance(kind),
            guidance_text,
            "# People\n" + _people(store, cfg, bound=bound),
            "# Projects\n" + _projects(store, cfg),
        )
        if part.strip()
    )
    log = RunKnowledge(
        given=guidance_ids, stable_chars=len(guidance_text), rules_present=rule_ids, sections=bound.sections
    )
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=log.model_dump())
    return Packet(
        task,
        request,
        Cleaned("", 0, 0, False, 0),
        note,
        too_long=False,
        untrusted_material=True,
        cites=f"signal:{signal.id}",
        data_level=level,
        knowledge=log,
    )
