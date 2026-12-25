"""A rule written beside outside words (design 6.7, "Act, or ask one thing").

A person types a note on a mail, or in a conversation that read one, and the assistant writes a rule from it. The words
beside the note may have steered the rule, so it applies at once only when its text is all of what the person typed in
that one message, word for word (`typed_note.whole_message`), and the assistant added nothing to it that a person would
feel (`reaches`): no pause, no check, no reach past the item the note was typed on. Any other is one question: what they
typed beside what would be saved, with the words added and the words left out named, where the rule applies, and what it
pauses or checks. They save it, change it first, or don't save it. It waits for as long as they take, since a rule gives
power. With nothing from outside beside the note, a rule applies at once as before."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from engine import read_back, typed_note
from engine.projects import project_of
from engine.storage import StoreError, WriteContext

#: The name of the check that holds the rule, so the review and Today can tell this hold from any other.
CHECK = "rule-beside-note"
#: Why it waits, for the assistant's own record of the change; the screen words the question itself.
WAITS = "This rule isn't all of what you typed, word for word, and someone else's words were beside your note."
#: Why the person's own whole message waits all the same: what the assistant added beside the words.
REACHES = "You didn't type everything this rule would do, and someone else's words were beside your note."
#: Why a rule in a note that passes on someone else's words waits.
PASSED_ON = "You passed on what someone else said, and this rule comes from it."
#: The most of a long message shown beside the rule, and of one run of words it leaves out or adds, in characters.
MOST_SHOWN = 1000
MOST_RUN = 160


def is_held_for(outcome: dict[str, Any]) -> bool:
    """Whether a changeset's outcome waits on this question."""
    return outcome.get("status") == "held" and any(p.get("check") == CHECK for p in outcome.get("problems") or [])


def reaches(view: Any, op: Any, item: tuple[str, str] | None) -> bool:
    """Whether a rule does more than its words say, by a field the assistant filled in: it holds off questions about a
    record (`pauses`), runs a check that can hold or refuse the assistant's work (`check`), or was given a reach that
    isn't the place of the item the note was typed on (its project, its type, the people on it). With no reach given it
    applies as its words read, and with no item every reach is one the person hasn't seen. What a rule is said to
    constrain decides nothing: it only counts how often the rule was used."""
    if op.pauses or op.check:
        return True
    scope = op.applies_to
    if scope.task_kinds or scope.filter or scope.except_:
        return True
    record = view.get(*item) if item is not None else None
    if record is None:
        return bool(scope.projects or scope.records or scope.people)
    return (
        any(p != project_of(record) for p in scope.projects)
        or any(target.partition(".")[0] != record.kind for target in scope.records)
        or not all(read_back.mentions(record.data, [p]) for p in scope.people)
    )


def asks(text: str, note: str) -> dict[str, Any]:
    """What the question needs kept with the step: what the person typed."""
    return {"typed": typed_note.around(text, note, MOST_SHOWN)}


def _run(words: str) -> str:
    return words if len(words) <= MOST_RUN else words[:MOST_RUN].rsplit(" ", 1)[0] + "…"


def question(op: dict[str, Any], kept: dict[str, Any]) -> dict[str, Any]:
    """The question as the screens show it: the rule that would be saved, what was typed, and the difference."""
    text = " ".join(str(op.get("text") or "").split())
    added, left_out = ([_run(w) for w in runs] for runs in typed_note.difference(text, kept["typed"]))
    return {"item": text, "typed": kept["typed"], "added": added, "left_out": left_out}


def save(store: Any, cfg: Any, changeset_id: str, index: int, text: str | None = None, *, ws: Any = None) -> bool:
    """The person's yes to the rule, in the words given when they changed them (then the change is a correction of the
    assistant's wording). A rule that contradicts one in force isn't applied yet: which wins is the next question on the
    same line. Returns whether the rule is in force."""
    from engine import learn, rule_contradiction
    from engine.applier import release
    from engine.ops import CHANGESET, RuleAddOp

    cs = store.read().get("changeset", changeset_id)
    outcomes = cs.data["ops"] if cs is not None else []
    if not 0 <= index < len(outcomes) or not is_held_for(outcomes[index]):
        raise StoreError("that item isn't a rule waiting for you")
    before = str(outcomes[index]["op"].get("text") or "")
    wanted = " ".join((text if text is not None else before).split())
    raw = {**outcomes[index]["op"], "text": wanted}
    op = CHANGESET.validate_python({"ops": [raw]}, context={"op_models": store.plugins.ops}).ops[0]
    assert isinstance(op, RuleAddOp)
    against = rule_contradiction.contradicted(store.read(), op)
    now = datetime.now(UTC)
    if against:
        why = rule_contradiction.held_message(against)
        outcomes[index].update(
            op=raw,
            asks=None,
            reason=why,
            problems=[{"check": rule_contradiction.CHECK, "severity": "hold", "op": index, "message": why}],
        )
        with store.transaction() as tx:
            w = WriteContext(actor="pm", trust="trusted", op="changeset.release")
            tx.update("changeset", changeset_id, {"ops": outcomes}, w, read_version=cs.version)
    else:
        release(store, cfg, changeset_id, index, ws=ws, instead=op)
    if wanted != " ".join(before.split()):
        with store.transaction() as tx:
            data = {
                "kind": "edited",
                "refs": [changeset_id],
                "changeset": changeset_id,
                "run": cs.data.get("run"),
                "note": f"rule: was {before!r}, now {wanted!r}",
                "at": now.isoformat(),
            }
            learn.record(tx, cfg, data, WriteContext(actor="pm", trust="trusted", op="edited"), now)
    return not against
