"""Knowledge as records (design 6.22): lessons, glossary entries, routing entries and style notes.

The four kinds share one shape (`engine.records.KnowledgeRecord`). They change only through the ops here, so every
change is in the ledger with Undo. What is learned is in use at once, marked with where it came from, and the person
takes a wrong one out ("That's wrong"). Two things never happen without them: learning that grants power
(`engine.learning_effects`), and learning that says something else than what is in use for the same word. Those are
steps held for the person's yes (`held_for`), never entries that wait. What the reader can't tell about is neither used
nor asked until another message says it too (`seen_elsewhere`). What a message says a word means is never a step held:
what isn't used at once is kept as not used, with why (`from_outside`). Nothing the person took out comes back in the
same words (`said_no`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from engine import addresses, learning_effects
from engine.language_words import language_words
from engine.plain_errors import reason_of
from engine.records import REGISTRY, KnowledgeRecord, Person, kind_label, path_field, ref_fields, values_at
from engine.references import join_scope
from engine.storage import StoreError, WriteContext

#: The record kinds that are knowledge, in the order they are listed.
KINDS: tuple[str, ...] = tuple(kind for kind, model in REGISTRY.items() if issubclass(model, KnowledgeRecord))
#: The kind each add or update op writes.
OP_KIND = {
    "lesson.add": "lesson",
    "lesson.update": "lesson",
    "glossary.add": "glossary_entry",
    "glossary.update": "glossary_entry",
    "routing.add": "routing_entry",
    "style.add": "style_note",
}
#: The fields each add op gives beyond the fields every entry has.
OWN_FIELDS = {
    "lesson": ("guard", "signal", "kind_of_work", "mail", "instead_of"),
    "glossary_entry": ("term", "meaning", "confidence", "project", "id_patterns", "routine"),
    "routing_entry": ("topic", "person", "team", "negative", "look_up", "kind_of_work"),
    "style_note": ("audience", "observation"),
}
#: The kinds whose reach over a kind of work is applied as a marked guess until the person makes it their own.
GUESS_KINDS = ("lesson", "routing_entry")
_ANY_POWER = "This could decide who gets something, who is trusted, what is paid, or what is deleted or closed."
#: Why a step that would teach the assistant something waits, by the check that holds it.
GIVES_POWER, CANT_TELL, KNOWN_OTHERWISE = "gives-power", "cant-tell", "known-otherwise"
IN_CHARGE = "in-charge"
WAITS = {
    GIVES_POWER: f"{_ANY_POWER} It isn't used unless you say yes.",
    CANT_TELL: "More than one message says this, and it isn't clear that it only says what something is. It isn't used "
    "unless you say yes.",
    KNOWN_OTHERWISE: "This says something else than what is in use for the same word. That stays in use until you say "
    "yes to this.",
    IN_CHARGE: "This says what somebody does or decides, and it comes from words you pasted. It isn't used "
    "unless you say yes.",
}
#: What in a piece of learning gives power (`learning_effects.power_in`), as the person is told why it waits.
_NAMES = {
    learning_effects.ACCOUNT: "This names an account or a long number, which could decide what is paid.",
    learning_effects.ADDRESS: "This names an address, which could decide where something goes.",
    learning_effects.AMOUNT: "This names an amount, which could decide what is paid.",
    learning_effects.PAYEE: "This could decide who is paid.",
    learning_effects.TRUST: "This could decide who is trusted, or what someone may do.",
    learning_effects.GOES: "This says where something goes, or what has to be done.",
    learning_effects.ASSISTANT: "This says what the assistant does.",
    learning_effects.SPEND: "This could decide what is paid or bought.",
    learning_effects.SEND: "This could decide what is sent, and to whom.",
    learning_effects.DELETE: "This could decide what is deleted.",
    learning_effects.CLOSE: "This could decide what is closed or dropped.",
    learning_effects.EVERY: "This would decide for every item of a kind of work.",
}
_UNREAD = "This is worded in a way the assistant can't read in full."
_UNLESS_YES = "It isn't used unless you say yes."


class WaitsForYes(StoreError):
    """A piece of learning that is fine as it is and isn't used before the person says yes: held, never refused."""


#: The states an entry can still be changed in.
EDITABLE = ("proposed", "active")

#: The fields of an entry the applier fills in, as stand-ins while a new entry is checked.
_STAND_IN = {"id": "X-1", "origin": "assistant", "learned_at": "2000-01-01T00:00:00Z", "status": "proposed"}
_PERSON_ID = re.compile(rf"^{re.escape(Person.prefix)}-[0-9]+$")


def _stored(value: Any) -> Any:
    """A field of an op as it is stored: a nested model as its plain values."""
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def was_in_use(data: dict[str, Any]) -> bool:
    """Whether an entry was ever in use, whatever became of it since."""
    return data.get("status") in ("active", "retired") or bool(data.get("activated") or data.get("kept_at"))


def kind_of(entry_id: str) -> str | None:
    """The knowledge kind an id belongs to, from its prefix; None for an id that is no entry's."""
    prefix, _, number = entry_id.rpartition("-")
    if not number.isdigit():
        return None
    return next((kind for kind in KINDS if REGISTRY[kind].prefix == prefix), None)


def _words(err: ValidationError) -> str:
    first = err.errors()[0]
    return reason_of(first)


def references_problem(view: Any, kind: str, data: dict[str, Any], only: set[str] | None = None) -> str | None:
    """Why the records an entry names can't stand, or None: each must exist. With `only`, just the references in
    those top-level fields are checked (a change leaves the others as they were)."""
    for path, target in ref_fields(REGISTRY[kind]):
        if only is not None and path_field(path) not in only:
            continue
        for value in values_at(data, path):
            if value is not None and view.get(target, value) is None:
                return f"there is no {kind_label(REGISTRY.get(target), target)} {value}"
    audience = data.get("audience")
    if (
        kind == "style_note"
        and (only is None or "audience" in only)
        and isinstance(audience, str)
        and _PERSON_ID.match(audience)
        and view.get("person", audience) is None
    ):
        return f"there is no person {audience}"
    return None


def _entry(view: Any, op: Any) -> tuple[Any, str | None]:
    """The entry an update or retire op names, and why it can't be used (None when it can)."""
    kind = OP_KIND.get(op.op) or kind_of(op.id)
    if kind is None:
        return None, f"{op.id} isn't a lesson, glossary entry, routing entry or style note"
    if kind_of(op.id) != kind:
        return None, f"{op.id} isn't a {kind_label(REGISTRY[kind], kind)}"
    found = view.get(kind, op.id)
    if found is None:
        return None, f"there is no {kind_label(REGISTRY[kind], kind)} {op.id}"
    return found, None


def problem(view: Any, op: Any) -> str | None:
    """Why a knowledge op can't apply as it stands, or None: what it names exists, it leaves the entry valid, and an
    entry only changes while it is proposed or active (only an active one can be retired)."""
    if op.op in ("lesson.add", "glossary.add", "routing.add", "style.add"):
        kind = OP_KIND[op.op]
        data = op.model_dump(mode="json", exclude={"op", "group", "evidence", "for_every", "placed"}, by_alias=True)
        if (why := references_problem(view, kind, data)) is not None:
            return why
        try:
            REGISTRY[kind].model_validate({**_STAND_IN, **data})
        except ValidationError as err:
            return _words(err)
        return None
    found, why = _entry(view, op)
    if why is not None:
        return why
    if op.op == "knowledge.retire":
        return None if found.data["status"] == "active" else "That isn't in use, so there is nothing to retire"
    if found.data["status"] not in EDITABLE:
        return f"{op.id} is {found.data['status']} and can't be changed"
    changes = op.changes()
    kind = found.kind
    try:
        REGISTRY[kind].model_validate({**found.data, **changes})
    except ValidationError as err:
        return _words(err)
    return references_problem(view, kind, {**found.data, **changes}, only=set(changes))


@dataclass(frozen=True)
class Standing:
    """Who an op comes from, as an entry records it: `person` is true for the person's own words or their own act,
    `pm` is the person who acts then, and `origin`, `trust`, `source` and `request` say what the entry came from."""

    person: bool
    pm: str | None
    origin: str
    trust: str
    source: str | None
    request: str | None
    now: str
    #: The watched source the message it was learned from was read from, when that message is not a saved input.
    watch: str | None = None
    #: How long a discard keeps a close proposal from being shown, and how alike its words must be to count.
    hold_days: int = 90
    alike: float = 0.8
    #: True for a restatement the assistant makes from one of the person's corrections: their act, so what it only
    #: describes is active at once.
    corrected: bool = False
    #: True for a correction that holds words the person pasted: they may be somebody else's, so what they teach about
    #: who is in charge of a kind of work waits.
    pasted: bool = False
    #: True when the app wrote the words itself from what the person pressed, with only a sender's address put in: the
    #: address says which mail the entry is about, and gives nobody anything.
    app_worded: bool = False
    #: The settings, so matching two entries can keep to each side (`proposals.same_reach`); None keeps nothing apart.
    cfg: Any = None


def _evidence(tx: Any, op: Any, cited: str | None, st: Standing) -> dict[str, Any] | None:
    quoted = getattr(op, "evidence", None)
    signal = getattr(op, "signal", None)
    changeset = None
    if signal is not None and (corrected := tx.get("signal", signal)) is not None:
        changeset = next((ref for ref in corrected.data.get("refs", []) if tx.get("changeset", ref) is not None), None)
    source = cited if cited and tx.get("source", cited) is not None else None
    watch = st.watch
    kept_to = getattr(op, "mail", None)
    if source is None and (
        (st.corrected and (kept_to or getattr(op, "for_every", None))) or (kept_to and kept_to.messages)
    ):
        source, watch = _corrected_message(tx, signal)
    found = {
        "quote": quoted.quote if quoted is not None else None,
        "source": source,
        "request": st.request if st.request and tx.get("request", st.request) is not None else None,
        "signal": signal,
        "changeset": changeset,
        "watch": watch,
    }
    return found if any(found.values()) else None


def _corrected_message(tx: Any, signal_id: str | None) -> tuple[str | None, str | None]:
    """The saved message a correction was about, or the watched source it is in when it was never handed in: what a
    lesson about that message rests on, so it is used on that message's side."""
    from engine import learn

    signal = tx.get("signal", signal_id) if signal_id else None
    if signal is None:
        return None, None
    original = learn.original_of(tx, signal.data)
    if original is not None and original.data.get("source"):
        return original.data["source"], None
    for ref in signal.data.get("refs") or []:
        if (kind := kind_of(ref)) is not None and (entry := tx.get(kind, ref)) is not None:
            # A correction of something learned is about the message that was learned from.
            rests = entry.data.get("evidence") or {}
            if rests.get("source") or rests.get("watch") or rests.get("signal") in (None, signal_id):
                return rests.get("source"), rests.get("watch")
            return _corrected_message(tx, rests["signal"])
        if tx.get("source", ref) is not None:
            return ref, None
        if (snapshot := tx.get("snapshot", ref)) is not None:
            return None, snapshot.data.get("source")
    return None, None


def _single_value(text: str) -> bool:
    from engine.proposals import single_value

    return single_value(text)


def apply(tx: Any, op: Any, w: WriteContext, st: Standing) -> list[dict[str, Any]]:
    """Apply a knowledge op. Returns the records touched."""
    if (why := problem(tx, op)) is not None:
        raise StoreError(why)
    if op.op == "knowledge.retire":
        current = tx.get(kind_of(op.id), op.id)
        tx.update(current.kind, op.id, {"status": "retired"}, w, read_version=current.version)
        return [{"kind": current.kind, "id": op.id}]
    if op.op in ("lesson.update", "glossary.update"):
        current = tx.get(OP_KIND[op.op], op.id)
        changes = op.changes()
        if "applies_to" in changes:
            changes["applies_to"] = join_scope(tx, changes["applies_to"])
        tx.update(current.kind, op.id, changes, w, read_version=current.version)
        return [{"kind": current.kind, "id": op.id}]
    from engine import proposals

    kind = OP_KIND[op.op]
    kept = st.person and st.pm is not None
    if (why := unfit(op, st)) is not None:
        raise StoreError(why)
    data = _data(tx, op, st, (w.evidence or {}).get("source") or st.source)
    if kept:
        data.update(status="active", kept_by=st.pm, kept_at=st.now)
        if learning_effects.grants_power(kind, data):
            data["trust"] = "trusted"  # they read this wording and said yes to it, so it is theirs
        twin = _word_in_use(tx, kind, data, st)
        if twin is not None and (twin.data.get("kept_by") is None or disagrees(kind, data, twin.data)):
            return take_over(tx, kind, twin, data, w)
        return [{"kind": kind, "id": tx.create(kind, data, w).id}]
    if (held := held_for(tx, kind, data, st)) is not None:
        raise WaitsForYes(why_waits(kind, data, held, st))
    if (aside := set_aside_reason(tx, kind, data, st)) is not None:
        return [set_aside(tx, kind, data, w, aside)]
    own = st.origin == "person"
    data.update(
        status="active",
        kept_by=st.pm if own else None,
        kept_at=st.now,
        activated="person_note" if own else "correction" if st.corrected else "input",
    )
    if st.corrected and kind in GUESS_KINDS and data.get("kind_of_work"):
        # What the person's own correction taught about a whole kind of work decides for items they never saw, so every
        # step it decides is marked, and one press on the item takes it back.
        data["guess_until_kept"] = True
    twin = proposals.duplicate_of(tx, kind, data, alike=st.alike, cfg=st.cfg)
    if twin is None:
        other = None if own or st.corrected else _under_its_other_name(tx, kind, data, st, w)
        return [{"kind": kind, "id": other or tx.create(kind, data, w).id}]
    # It says what an entry already says: one stays, with this evidence linked.
    if own or st.corrected:
        if twin.data.get("kept_by") is None and disagrees(kind, data, twin.data):
            return take_over(tx, kind, twin, data, w)
    elif kind == "glossary_entry" and _knows_more(data, twin.data):
        # A meaning learned for a word only known to be unknown replaces the unknown. One the person kept stays, and so
        # does one that came from elsewhere when this came from outside: it would wear that entry's trust and origin.
        elsewhere = data.get("trust") == "untrusted" and _came_from(data) != _came_from(twin.data)
        if twin.data.get("kept_by") is not None or elsewhere:
            return [{"kind": kind, "id": tx.create(kind, data, w).id}]
        return take_over(tx, kind, twin, data, w)
    merge_into(tx, kind, twin, data.get("evidence"), w)
    return [{"kind": kind, "id": twin.id}]


def _agreeing(view: Any, op: Any, st: Standing) -> list[dict[str, Any]]:
    """The evidence of the earlier lesson that one learned from a correction agrees with (checked before,
    `learn.keep_to_message`), so what now holds for every such message shows that it rests on both corrections."""
    named = getattr(op, "for_every", None) if st.corrected else None
    earlier = view.get("lesson", named) if named and kind_of(named) == "lesson" else None
    if earlier is None:
        return []
    return [e for e in (earlier.data.get("evidence"), *(earlier.data.get("more_evidence") or [])) if e]


def unfit(op: Any, st: Standing) -> str | None:
    """Why an add op teaches nothing (a value or a code from one item, a meaning the item doesn't give), or None. The
    person's own words are never judged."""
    from engine import proposals

    if st.person and st.pm is not None:
        return None
    if op.op == "lesson.add" and _single_value(op.text):
        return (
            "a number or code from one item is a fact about that item, not a lesson: state what holds for the next "
            "one, or propose nothing"
        )
    if op.op != "glossary.add":
        return None
    if (why := proposals.junk_term(op.term)) is not None or st.origin == "person" or st.corrected:
        return why
    return proposals.junk_meaning(op.text, op.meaning, op.evidence.quote if op.evidence else None)


def _assistant(cfg: Any) -> str | None:
    """The name the assistant goes by here."""
    return cfg.workspace.assistant_name if cfg is not None else None


def postal_patterns(cfg: Any) -> list[str]:
    """The patterns that find a postal address here."""
    return addresses.address_patterns(cfg.language) if cfg is not None else []


def _data(view: Any, op: Any, st: Standing, cited: str | None, *, soft: bool = False) -> dict[str, Any]:
    """The entry an add op makes, before what its standing decides. With `soft`, a name in its reach that matches
    nothing is left as written (applying it refuses that; looking at it doesn't)."""
    data = {
        "text": op.text,
        "evidence": _evidence(view, op, cited, st),
        "origin": st.origin,
        "trust": st.trust,
        "learned_at": st.now,
        "applies_to": join_scope(view, op.applies_to.model_dump(mode="json", by_alias=True), soft=soft),
        **{name: _stored(getattr(op, name)) for name in OWN_FIELDS[OP_KIND[op.op]]},
    }
    if beside := _agreeing(view, op, st):
        data["more_evidence"] = beside
    if op.op != "glossary.add" or st.origin != "input" or st.corrected or st.person:
        return data
    reads = {"assistant": _assistant(st.cfg), "postal": postal_patterns(st.cfg)}
    if op.confidence != "unknown":
        # What the thing does, sends or offers is left out when only what it is can come into use.
        if (part := learning_effects.what_it_is(data, **reads)) is not None:
            data |= learning_effects.word_says(op.term, part)
    elif learning_effects.grants_power("glossary_entry", data, **reads):
        # Nobody has said what the word means, so what the input says around it is no meaning. When those words may
        # grant power, the word is kept by its name alone, and there is nothing to ask a yes for.
        data |= {"text": op.term, "meaning": op.term}
    return data


def held_step(view: Any, op: Any, st: Standing) -> tuple[str, str] | None:
    """The check that holds a step that would teach the assistant something and why it waits in words, or None when it
    applies: `held_for` over what the step would add."""
    if op.op == "rule.add":
        # A rule is described by its words alone: nothing else in it is compared.
        data = {
            "text": op.text,
            "applies_to": join_scope(view, op.applies_to.model_dump(mode="json", by_alias=True), soft=True),
            "evidence": _evidence(view, op, st.source, st),
        }
        return _held_because(view, "rule", data, st)
    if op.op not in OP_KIND or not op.op.endswith(".add") or unfit(op, st) is not None:
        return None  # what teaches nothing is refused, never asked about
    return _held_because(view, OP_KIND[op.op], _data(view, op, st, st.source, soft=True), st)


def _held_because(view: Any, kind: str, data: dict[str, Any], st: Standing) -> tuple[str, str] | None:
    held = held_for(view, kind, data, st)
    return None if held is None else (held, why_waits(kind, data, held, st))


def held_for(view: Any, kind: str, data: dict[str, Any], st: Standing) -> str | None:
    """Why a piece of learning waits for the person, or None. The person's own words never do. What says the same as an
    entry in use changes nothing, and what the person took out or was already asked isn't asked again
    (`set_aside_reason`), so none of those waits."""
    why = _would_wait(view, kind, data, st)
    return None if why is None or set_aside_reason(view, kind, data, st) is not None else why


def _would_wait(view: Any, kind: str, data: dict[str, Any], st: Standing) -> str | None:
    from engine import proposals

    if st.person:
        return None
    corrected = st.corrected or st.origin == "person"
    twin = proposals.duplicate_of(view, kind, data, alike=st.alike, cfg=st.cfg)
    explains = twin is not None and kind == "glossary_entry" and not corrected and _knows_more(data, twin.data)
    # A first meaning for a word only known to be unknown is judged as any new one is: it would be what is used.
    if twin is not None and twin.data.get("status") == "active" and not explains:
        if not disagrees(kind, data, twin.data):
            return None
        if not corrected or twin.data.get("kept_by") is not None:
            return KNOWN_OTHERWISE
    if st.pasted and learning_effects.puts_in_charge(kind, data, names_of_people(view), everyday_names(st.cfg)):
        return IN_CHARGE
    reads = {"assistant": _assistant(st.cfg), "postal": postal_patterns(st.cfg)}
    if st.app_worded or not learning_effects.needs_yes(
        kind, data, corrected=corrected, own=st.origin == "person", **reads
    ):
        return None
    return GIVES_POWER if corrected or learning_effects.power_in(kind, data, **reads) is not None else CANT_TELL


def names_of_people(view: Any) -> set[str]:
    """What the people on file are called: each one's whole name, first and last name and other names."""
    found: set[str] = set()
    for person in view.shared_list("person"):
        full = str(person.data.get("full_name") or "").strip()
        found |= {full, full.split(" ")[0], full.split(" ")[-1], *(person.data.get("aliases") or [])}
    return {name for name in found if name.strip()}


def everyday_names(cfg: Any) -> frozenset[str]:
    """First names that are everyday words too ("will", "may"), which only a capital tells apart from the word."""
    words = language_words(cfg.language.to_you, "everyday_names") if cfg is not None else []
    return frozenset(str(word).casefold() for word in words)


def from_outside(kind: str, st: Standing) -> bool:
    """Whether this says what a word means in somebody else's words (mail, a feed, a file). Such a meaning is never a
    question: it is used when it only describes, and otherwise kept as not used, for the person to use themselves."""
    return kind == "glossary_entry" and st.origin == "input" and st.trust == "untrusted" and not st.corrected


def _why_not_used(view: Any, kind: str, data: dict[str, Any], held: str, st: Standing) -> str:
    """Why a word's meaning from outside is kept as not used, in words."""
    from engine import proposals

    if held == KNOWN_OTHERWISE:
        return proposals.OTHER_MEANING_REASON
    if held == CANT_TELL:
        again = seen_elsewhere(view, kind, data, st)
        return proposals.SAID_MORE_REASON if again else proposals.SEEN_ONCE_REASON
    reads = {"assistant": _assistant(st.cfg), "postal": postal_patterns(st.cfg)}
    named = learning_effects.power_in(kind, data, **reads)
    return (_NAMES.get(named or "") or _ANY_POWER).rstrip(".")


def what_it_gives(named: str | None) -> str:
    """What in some words gives power, in words, for the person to read back."""
    return _NAMES.get(named or "") or _ANY_POWER


def what_it_may_give() -> tuple[str, ...]:
    """Each thing that gives power, in words, as a set-aside entry's reason names it."""
    return (_ANY_POWER, *_NAMES.values())


def why_waits(kind: str, data: dict[str, Any], held: str, st: Standing) -> str:
    """Why a held piece of learning waits, in words: what in it gives power, named, and nothing that isn't in it."""
    if held != GIVES_POWER:
        return WAITS[held]
    named = learning_effects.power_in(kind, data, assistant=_assistant(st.cfg), postal=postal_patterns(st.cfg))
    if named is None:
        return f"{_UNREAD} {_UNLESS_YES}"
    return f"{_NAMES[named]} {_UNLESS_YES}" if named in _NAMES else WAITS[held]


def set_aside_reason(view: Any, kind: str, data: dict[str, Any], st: Standing) -> str | None:
    """Why a piece of learning is kept as set aside, never used and never asked, or None: the person took it out; it
    would wait for a yes and the person was already asked (the question still stands, or they said no); it is a word's
    meaning from outside, which never asks (`from_outside`); no other message has said yet what the reader can't tell
    about; or it is a message saying who does what, which is offered on a to-do
    that has nobody to do it (`owners.suggest_owner`)."""
    from engine import proposals

    if st.person:
        return None
    if said_no(view, kind, data, st):
        return proposals.NEAR_DISCARD_REASON
    why = _would_wait(view, kind, data, st)
    if why is None:
        # Asked about once and declined: the same meaning from another message doesn't come into use instead.
        return proposals.ASKED_REASON if from_outside(kind, st) and declined(view, kind, data) else None
    if kind == "routing_entry" and st.origin == "input" and not st.corrected and not st.pasted:
        return proposals.MENTIONED_REASON
    if asked_before(view, kind, data):
        return proposals.ASKED_REASON
    if from_outside(kind, st):
        return _why_not_used(view, kind, data, why, st)
    return proposals.SEEN_ONCE_REASON if why == CANT_TELL and not seen_elsewhere(view, kind, data, st) else None


def seen_elsewhere(view: Any, kind: str, data: dict[str, Any], st: Standing) -> bool:
    """Whether another message already said what the reader can't tell about: it is kept as seen once, over the same
    work, and what it rests on is not what this rests on. The same message read again is one message."""
    from engine import proposals

    subject, mine = proposals.subject_of(kind, data), proposals.evidence_keys(view, data)
    return any(
        found.data.get("discard_reason") in (proposals.SEEN_ONCE_REASON, proposals.SAID_MORE_REASON)
        and found.data.get("status") == "discarded"
        and proposals.subject_of(kind, found.data) == subject
        and not disagrees(kind, found.data, data)
        and proposals.scopes_overlap(found.data.get("applies_to") or {}, data.get("applies_to") or {})
        and proposals.same_reach(view, st.cfg, found.data, data)
        and bool(mine and proposals.evidence_keys(view, found.data) - mine)
        for found in view.list(kind)
    )


def set_aside(tx: Any, kind: str, data: dict[str, Any], w: WriteContext, reason: str) -> dict[str, Any]:
    """Keep a piece of learning on record as set aside. A repeat adds its evidence to the entry already set aside."""
    from engine import proposals

    subject = proposals.subject_of(kind, data)
    once = reason == proposals.SAID_MORE_REASON
    reasons = (reason, proposals.SEEN_ONCE_REASON) if once else (reason,)
    for found in tx.list(kind):
        d = found.data
        if d.get("status") != "discarded" or d.get("discard_reason") not in reasons:
            continue
        if proposals.subject_of(kind, d) == subject and not disagrees(kind, d, data):
            merge_into(tx, kind, found, data.get("evidence"), w)
            if d["discard_reason"] != reason:
                version = tx.get(kind, found.id).version
                tx.update(kind, found.id, {"discard_reason": reason}, w, read_version=version)
            return {"kind": kind, "id": found.id}
    data.update(status="discarded", discard_reason=reason)
    return {"kind": kind, "id": tx.create(kind, data, w).id}


def asked_before(view: Any, kind: str, data: dict[str, Any]) -> bool:
    """Whether the person has this very question already: a step that would teach the same words still waits for them,
    or they said no to one."""
    from engine import proposals

    asked = [
        outcome["op"]
        for changeset in view.find("changeset", {"status": "held"})
        for outcome in changeset.data.get("ops") or []
        if outcome.get("status") == "held" and proposals.ADDS.get((outcome.get("op") or {}).get("op")) == kind
    ]
    return any(_teaches_the_same(kind, op, data) for op in asked) or declined(view, kind, data)


def declined(view: Any, kind: str, data: dict[str, Any]) -> bool:
    """Whether the person said no to a step that would have taught the same words."""
    from engine import proposals

    return any(_teaches_the_same(kind, no.data, data) for no, _ in proposals.declined(view, kind))


def _teaches_the_same(kind: str, one: dict[str, Any], two: dict[str, Any]) -> bool:
    from engine import proposals

    return proposals.subject_of(kind, one) == proposals.subject_of(kind, two) and not disagrees(kind, one, two)


#: Words that say nothing of what a term means, left out when two meanings are compared.
_SMALL = frozenset(
    ("a", "an", "and", "are", "as", "at", "by", "for", "from", "in", "is", "it", "its", "of", "on", "or", "our")
    + ("that", "the", "their", "this", "to", "we", "with", "your")
)


def disagrees(kind: str, one: dict[str, Any], two: dict[str, Any]) -> bool:
    """Whether two entries for the same word give it meanings that share no word that says anything. Two ways to put one
    meaning nearly always share one; whether they really differ is the person's to say, so this only ever asks."""
    if kind != "glossary_entry" or "unknown" in (one.get("confidence"), two.get("confidence")):
        return False
    from engine.proposals import _norm

    a, b = (set(_norm(d.get("meaning")).split()) - _SMALL - set(_norm(d.get("term")).split()) for d in (one, two))
    return bool(a and b) and not a & b


def _word_in_use(tx: Any, kind: str, data: dict[str, Any], st: Standing) -> Any | None:
    """The entry in use for the same word over the same work, when the person now says what the word means."""
    from engine import proposals

    if kind != "glossary_entry":
        return None
    twin = proposals.duplicate_of(tx, kind, data, cfg=st.cfg)
    return twin if twin is not None and twin.data.get("status") == "active" else None


def _under_its_other_name(tx: Any, kind: str, data: dict[str, Any], st: Standing, w: WriteContext) -> str | None:
    """Join a word from a message to the entry in use that is the same thing by its full name or its initials, and
    give that entry's id; None when there is none. The longer name stays. An entry that isn't from messages alone is
    never changed: it takes the evidence when it goes by this name already, and the word is its own entry otherwise."""
    from engine import term_names

    if kind != "glossary_entry" or (other := term_names.other_of(tx, st.cfg, data)) is None:
        return None
    if data["term"] in term_names.names_of(other.data):
        merge_into(tx, kind, other, data.get("evidence"), w)
        return other.id
    if not term_names.learned_alone(other.data) or _came_from(data) != _came_from(other.data):
        return None
    if term_names.longer_first(other.data["term"], data["term"]):
        fields = term_names.with_initials(st.cfg, other.data, data["term"])
        more = [*(other.data.get("more_evidence") or []), *([data["evidence"]] if data.get("evidence") else [])]
        tx.update(kind, other.id, {**fields, "more_evidence": more}, w, read_version=other.version)
    else:
        fields = term_names.with_initials(st.cfg, data, other.data["term"])
        take_over(tx, kind, other, {**data, **fields}, w)
        tx.update(kind, other.id, {"term": fields["term"]}, w, read_version=tx.get(kind, other.id).version)
    return other.id


def take_over(tx: Any, kind: str, twin: Any, data: dict[str, Any], w: WriteContext) -> list[dict[str, Any]]:
    """What is now known of a word replaces what its entry said: one entry stays, with who said it and what it rests on
    now, the earlier evidence linked, and the earlier words in the ledger for Undo."""
    more = [e for e in (twin.data.get("evidence"), *(twin.data.get("more_evidence") or [])) if e]
    names = (
        "text",
        "meaning",
        "confidence",
        "evidence",
        "origin",
        "trust",
        "status",
        "kept_by",
        "kept_at",
        "activated",
    )
    fields = {n: data.get(n) for n in names if n in data or n == "activated"}
    fields.update({n: data[n] for n in ("id_patterns", "routine") if data.get(n)})
    tx.update(kind, twin.id, {**fields, "more_evidence": more}, w, read_version=twin.version)
    return [{"kind": kind, "id": twin.id}]


def merge_into(tx: Any, kind: str, existing: Any, evidence: dict[str, Any] | None, w: WriteContext) -> None:
    """Link a proposal's evidence to the entry it duplicates, when it adds any."""
    known = [existing.data.get("evidence"), *(existing.data.get("more_evidence") or [])]
    if evidence is not None and evidence not in known:
        more = [*(existing.data.get("more_evidence") or []), evidence]
        tx.update(kind, existing.id, {"more_evidence": more}, w, read_version=existing.version)


def _came_from(data: dict[str, Any]) -> tuple[Any, Any]:
    """How far an entry is trusted and where it came from."""
    return data.get("trust", "trusted"), data.get("origin")


def _knows_more(new: dict[str, Any], old: dict[str, Any]) -> bool:
    """Whether a glossary proposal gives a meaning for a term the entry it duplicates only knows to be unknown."""
    return (
        old.get("confidence") == "unknown"
        and new.get("confidence") not in (None, "unknown")
        and bool(new.get("meaning"))
    )


def said_no(view: Any, kind: str, data: dict[str, Any], st: Standing) -> bool:
    """Whether the person already took this out ("That's wrong", Stop using, or a discard): the same words never come
    back on their own, however long ago, and words close to them don't within `Standing.hold_days`. A correction the
    person made since is their newer word, and teaches again."""
    from datetime import datetime

    from engine import proposals

    since = None
    if st.corrected or st.origin == "person":
        signal = view.get("signal", (data.get("evidence") or {}).get("signal") or "")
        since = proposals.at_of(signal.data["at"]) if signal is not None else datetime.fromisoformat(st.now)
    now = datetime.fromisoformat(st.now)
    return proposals.taken_out(view, kind, data, now, st.hold_days, st.alike, st.cfg, corrected_at=since) is not None


# ---- the person's own acts -------------------------------------------------------------------------------------------


def default_reach(view: Any, cfg: Any, found: Any) -> str | None:
    """The one side an entry reaches because it was learned there, or None: it has more than one side, or none, or its
    scope is not the whole workspace. It reaches only that side unless the person chooses every side (design 6.22)."""
    from engine import provenance

    if not provenance.has_sides(view, cfg) or found.data.get("every_side"):
        return None
    if ((found.data.get("applies_to") or {}).get("scope") or "workspace") != "workspace":
        return None
    tied = provenance.knowledge_sides(view, cfg, found)
    return next(iter(tied)) if tied and len(tied) == 1 else None


def reuse_fields(found: Any, person: str, now: str) -> dict[str, Any]:
    """The fields that bring a retired, set-aside or never-used entry back into use: it is active again,
    with the person as the one who kept it, and what was said against it is cleared. Raises StoreError for an entry
    that is in use."""
    if found.data["status"] not in ("retired", "discarded", "expired"):
        raise StoreError("That is already in use")
    fields: dict[str, Any] = {"status": "active", "kept_by": person, "kept_at": now, "discard_reason": None}
    if found.data.get("trust") == "untrusted":
        # Choosing to use it again, having seen its wording, is the person's own Keep; the source stays beside it as
        # evidence.
        fields["trust"] = "trusted"
    return fields


def is_keep(kind: str, current: dict[str, Any], fields: dict[str, Any]) -> bool:
    """Whether a change brings a piece of knowledge or a rule back into use, which may also make its content trusted,
    because the person who chose to use it again is its author."""
    return (
        (kind in KINDS or kind == "rule")
        and current.get("status") in ("proposed", "retired", "discarded", "expired")
        and fields.get("status") == "active"
        and set(fields)
        <= {"status", "kept_by", "kept_at", "trust", "text", "applies_to", "discard_reason", "every_side"}
        and fields.get("discard_reason") is None
        and fields.get("trust", "trusted") == "trusted"
    )


def is_guess(data: dict[str, Any]) -> bool:
    """Whether an entry is applied as a marked guess: it was learned from one of the person's corrections, it reaches
    a whole kind of work, and the person hasn't made it their own."""
    return bool(data.get("guess_until_kept") and data.get("status") == "active" and not data.get("kept_by"))


def guessed_by(view: Any, entry_id: str) -> list[Any]:
    """The open to-dos that still carry a guess the entry made (`Action.by_kind`), with the owners they would have had,
    so taking them back puts those owners back."""
    return [
        a
        for a in view.list("action")
        if a.data.get("status") in ("open", "held")
        and (a.data.get("by_kind") or {}).get("entry") == entry_id
        and (a.data.get("by_kind") or {}).get("owners_before")
    ]
