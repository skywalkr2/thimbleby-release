"""Knowledge as records (design 6.22): lessons, glossary entries, routing entries and style notes.

The four kinds share one shape (`engine.records.KnowledgeRecord`). They change only through the ops here, so every
change is in the ledger with Undo. An entry added from the person's own words is active at once, and so is one that
only describes and restates one of their corrections. Any other entry is added as a proposal, which changes nothing
while it is proposed: one that only describes becomes active once enough different messages agree (`corroborate`), and
one that grants power (`engine.learning_effects`) never does from an input and waits for the person. Keep, Discard and
Retire are the person's own acts, built here as the fields they change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from engine import learning_effects
from engine.plain_errors import reason_of
from engine.records import REGISTRY, KnowledgeRecord, Person, kind_label, ref_fields, values_at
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
    "lesson": ("guard", "signal", "kind_of_work"),
    "glossary_entry": ("term", "meaning", "confidence", "project", "id_patterns", "routine"),
    "routing_entry": ("topic", "person", "team", "negative", "look_up", "kind_of_work"),
    "style_note": ("audience", "observation"),
}
#: The kinds a run may use as a guess while they wait for the person's Keep.
GUESS_KINDS = ("lesson", "routing_entry")
#: The states an entry can still be changed in.
EDITABLE = ("proposed", "active")

#: The fields of an entry the applier fills in, as stand-ins while a new entry is checked.
_STAND_IN = {"id": "X-1", "origin": "assistant", "learned_at": "2000-01-01T00:00:00Z", "status": "proposed"}
_PERSON_ID = re.compile(rf"^{re.escape(Person.prefix)}-[0-9]+$")


def _stored(value: Any) -> Any:
    """A field of an op as it is stored: a nested model as its plain values."""
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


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
        if only is not None and path.split(".")[0].removesuffix("[]") not in only:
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
        data = op.model_dump(mode="json", exclude={"op", "group", "evidence"}, by_alias=True)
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
    #: How many different messages must say the same thing before what mail taught is used (design 6.22).
    corroborate: int = 3
    #: The settings, so matching two entries can keep to each side (`proposals.same_reach`); None keeps nothing apart.
    cfg: Any = None


def _evidence(tx: Any, op: Any, w: WriteContext, st: Standing) -> dict[str, Any] | None:
    quoted = getattr(op, "evidence", None)
    cited = (w.evidence or {}).get("source") or st.source
    signal = getattr(op, "signal", None)
    changeset = None
    if signal is not None and (corrected := tx.get("signal", signal)) is not None:
        changeset = next((ref for ref in corrected.data.get("refs", []) if tx.get("changeset", ref) is not None), None)
    found = {
        "quote": quoted.quote if quoted is not None else None,
        "source": cited if cited and tx.get("source", cited) is not None else None,
        "request": st.request if st.request and tx.get("request", st.request) is not None else None,
        "signal": signal,
        "changeset": changeset,
        "watch": st.watch,
    }
    return found if any(found.values()) else None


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
    if kind == "lesson" and not kept and _single_value(op.text):
        raise StoreError(
            "a number or code from one item is a fact about that item, not a lesson: state what holds for the next "
            "one, or propose nothing"
        )
    if kind == "glossary_entry" and not kept and (why := proposals.junk_term(op.term)) is not None:
        raise StoreError(why)
    if (
        kind == "glossary_entry"
        and not kept
        and st.origin != "person"
        and not st.corrected
        and (why := proposals.junk_meaning(op.text, op.meaning, op.evidence.quote if op.evidence else None)) is not None
    ):
        raise StoreError(why)
    data: dict[str, Any] = {
        "text": op.text,
        "evidence": _evidence(tx, op, w, st),
        "origin": st.origin,
        "trust": st.trust,
        "learned_at": st.now,
        "status": "active" if kept else "proposed",
        "kept_by": st.pm if kept else None,
        "kept_at": st.now if kept else None,
        "applies_to": join_scope(tx, op.applies_to.model_dump(mode="json", by_alias=True)),
        **{name: _stored(getattr(op, name)) for name in OWN_FIELDS[kind]},
    }
    if not kept and st.corrected and kind in GUESS_KINDS and learning_effects.grants_power(kind, data):
        # What the person's own correction taught waits for their Keep when it grants power, and is used meanwhile only
        # as a guess the person sees marked, never silently.
        data["guess_until_kept"] = True
    if not kept and (st.corrected or st.origin == "person") and not learning_effects.grants_power(kind, data):
        # The person's own typed words, and what one of their corrections taught, apply at once when they only
        # describe. Whatever grants power waits for the person, as any proposal does.
        data.update(
            status="active",
            kept_by=st.pm if st.origin == "person" else None,
            kept_at=st.now,
            activated="person_note" if st.origin == "person" else "correction",
        )
        twin = proposals.duplicate_of(tx, kind, data, alike=st.alike, cfg=st.cfg)
        if twin is not None:
            # It says what an entry already says: one stays, with this evidence linked, and a tentative one is now
            # active because the person's own act agrees with it.
            merge_into(tx, kind, twin, data.get("evidence"), w)
            if twin.data.get("status") == "proposed":
                current = tx.get(kind, twin.id)
                fields = {k: data[k] for k in ("status", "kept_by", "kept_at", "activated")}
                tx.update(kind, twin.id, fields, w, read_version=current.version)
            return [{"kind": kind, "id": twin.id}]
    elif not kept:
        held = proposal_rules(tx, kind, data, w, st)
        if held is not None:
            return held
        if (close := close_to_discard(tx, kind, data, st)) is not None:
            data.update(status="discarded", discard_reason=close)
    return [{"kind": kind, "id": tx.create(kind, data, w).id}]


def merge_into(tx: Any, kind: str, existing: Any, evidence: dict[str, Any] | None, w: WriteContext) -> None:
    """Link a proposal's evidence to the entry it duplicates, when it adds any."""
    known = [existing.data.get("evidence"), *(existing.data.get("more_evidence") or [])]
    if evidence is not None and evidence not in known:
        more = [*(existing.data.get("more_evidence") or []), evidence]
        tx.update(kind, existing.id, {"more_evidence": more}, w, read_version=existing.version)


def proposal_rules(
    tx: Any, kind: str, data: dict[str, Any], w: WriteContext, st: Standing
) -> list[dict[str, Any]] | None:
    """A proposal that says what an active or proposed entry of its kind already says merges into it: one stays, with
    the evidence linked. Returns the entry it merged into, or None when it is not a duplicate."""
    from engine import proposals

    existing = proposals.duplicate_of(tx, kind, data, alike=st.alike, cfg=st.cfg)
    if existing is None:
        return None
    if kind == "glossary_entry" and _knows_more(data, existing.data):
        # A meaning learned for a term only known to be unknown replaces the unknown while it is still a proposal; an
        # unknown the person already kept stays, and the meaning is proposed beside it for them to keep.
        if existing.data.get("status") != "proposed":
            return None
        # A meaning from outside content never takes over a proposal that came from elsewhere: it would wear that
        # proposal's trust and origin. It is proposed beside it, as what it is, for the person to keep one.
        if data.get("trust") == "untrusted" and _came_from(data) != _came_from(existing.data):
            return None
        old = existing.data.get("evidence")
        more = [e for e in [old, *(existing.data.get("more_evidence") or [])] if e]
        changes = {f: data[f] for f in ("text", "meaning", "confidence", "evidence") if data.get(f) is not None}
        tx.update(kind, existing.id, {**changes, "more_evidence": more}, w, read_version=existing.version)
        corroborate(tx, kind, existing.id, w, st)
        return [{"kind": kind, "id": existing.id}]
    merge_into(tx, kind, existing, data.get("evidence"), w)
    corroborate(tx, kind, existing.id, w, st)
    return [{"kind": kind, "id": existing.id}]


def corroborate(tx: Any, kind: str, entry_id: str, w: WriteContext, st: Standing) -> bool:
    """Make a tentative entry active when enough different messages agree on it (`Standing.corroborate`). Never for
    one that grants power, however many agree, and never for one from the person's own words. Returns whether it
    became active."""
    from engine import proposals

    current = tx.get(kind, entry_id)
    if current is None or current.data.get("status") != "proposed" or current.data.get("origin") == "person":
        return False
    if learning_effects.grants_power(kind, current.data):
        return False
    if proposals.corroboration(tx, current.data, st.cfg) < st.corroborate:
        return False
    tx.update(
        kind,
        entry_id,
        {"status": "active", "kept_at": st.now, "activated": "agreement"},
        w,
        read_version=current.version,
    )
    return True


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


def close_to_discard(tx: Any, kind: str, data: dict[str, Any], st: Standing) -> str | None:
    """The reason a proposal is kept as discarded and not shown, when it is close to one the person discarded
    recently; None when it is shown."""
    from datetime import datetime

    from engine import proposals

    now = datetime.fromisoformat(st.now)
    if proposals.near_discard(tx, kind, data, now, st.hold_days, st.alike, st.cfg) is None:
        return None
    return proposals.NEAR_DISCARD_REASON


# ---- the person's own acts -------------------------------------------------------------------------------------------


def keep_fields(
    found: Any, person: str, now: str, *, text: str | None = None, applies_to: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The fields that keep a proposed entry: it becomes active, with the person as its author. The person may have
    changed its wording or what it applies to, which is then their own wording. Raises StoreError for an entry that
    isn't proposed."""
    if found.data["status"] != "proposed":
        raise StoreError(f"{found.id} isn't waiting to be kept")
    fields: dict[str, Any] = {"status": "active", "kept_by": person, "kept_at": now}
    if found.data.get("trust") == "untrusted":
        # The person has read the restatement and its target and kept them as their own words; the source stays
        # beside it as evidence from outside.
        fields["trust"] = "trusted"
    if text is not None:
        fields["text"] = text
    if applies_to is not None:
        fields["applies_to"] = applies_to
    return fields


def default_reach(view: Any, cfg: Any, found: Any) -> str | None:
    """The one side an entry would reach when kept without a choice, or None when it needs none: it has more than one
    side, or none, or the person narrowed it already (its scope is not the whole workspace). An entry from one side
    reaches only that side unless the person chooses every side (design 6.22)."""
    from engine import provenance

    if not provenance.has_sides(view, cfg) or found.data.get("every_side"):
        return None
    if ((found.data.get("applies_to") or {}).get("scope") or "workspace") != "workspace":
        return None
    tied = provenance.knowledge_sides(view, cfg, found)
    return next(iter(tied)) if tied and len(tied) == 1 else None


def keep_reach(view: Any, cfg: Any, found: Any, *, every_side: bool, scope_given: bool) -> dict[str, Any]:
    """The fields that settle the reach of an entry kept from one side: "Every side" (the person's own choice) is
    stored on the entry, which then reads as general; otherwise the entry is narrowed to its side. Nothing when the
    person gave a scope of their own, or the entry has no single side (`default_reach`)."""
    side = None if scope_given else default_reach(view, cfg, found)
    if side is None:
        return {}
    if every_side:
        return {"every_side": True}
    scope = {k: v for k, v in (found.data.get("applies_to") or {}).items() if k != "except"}
    return {"applies_to": {**scope, "scope": "projects", "projects": [side]}}


def reuse_fields(found: Any, person: str, now: str) -> dict[str, Any]:
    """The fields that bring a retired or set-aside entry back into use: it is active again, with the person as the one
    who kept it, and what was said against it is cleared. Raises StoreError for an entry that is in use or waiting."""
    if found.data["status"] not in ("retired", "discarded"):
        raise StoreError("That is already in use or waiting for your OK")
    fields: dict[str, Any] = {"status": "active", "kept_by": person, "kept_at": now, "discard_reason": None}
    if found.data.get("trust") == "untrusted":
        # Choosing to use it again, having seen its wording, is the person's own Keep; the source stays beside it as
        # evidence.
        fields["trust"] = "trusted"
    return fields


def discard_fields(found: Any, reason: str | None) -> dict[str, Any]:
    """The fields that discard a proposed entry, keeping it with the reason. Raises StoreError for an entry that isn't
    proposed."""
    if found.data["status"] != "proposed":
        raise StoreError(f"{found.id} isn't waiting to be kept")
    return {"status": "discarded", "discard_reason": (reason or "").strip() or None}


def just_this_time_fields(found: Any) -> dict[str, Any]:
    """The fields that set a proposed entry aside as right for this case but not a pattern: discarded, with that as
    its reason. Raises StoreError for an entry that isn't proposed."""
    from engine.proposals import JUST_THIS_TIME_REASON

    return discard_fields(found, JUST_THIS_TIME_REASON)


def is_keep(kind: str, current: dict[str, Any], fields: dict[str, Any]) -> bool:
    """Whether a change is Keep: a proposal of a kind of knowledge or a rule becoming active (or a retired or set-aside
    one brought back into use), which may also make its content trusted, because the person is the author of what they
    kept."""
    return (
        (kind in KINDS or kind == "rule")
        and current.get("status") in ("proposed", "retired", "discarded")
        and fields.get("status") == "active"
        and set(fields)
        <= {"status", "kept_by", "kept_at", "trust", "text", "applies_to", "discard_reason", "every_side"}
        and fields.get("discard_reason") is None
        and fields.get("trust", "trusted") == "trusted"
    )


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
