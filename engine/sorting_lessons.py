"""What the person's corrections teach the assistant's mail sorting (design 6.5 and 6.22).

Two corrections each teach one lesson for the sorting task kind, in the sender's own words: bringing in a message the
assistant's sorting (or a built-in rule) set aside, and setting aside by hand a message the sorting kept. The app writes
the lesson itself from the message's sender, so no run reads the message again and no subject or text of the message
reaches a lesson. It is in use at once, like a rule the person's own moves state; it merges with a lesson that already
says the same, and is not used again once the person took it out.
"""

from __future__ import annotations

from typing import Any

from engine import knowledge, provenance, set_aside
from engine.mail_sorting import KIND, RULE
from engine.names import People
from engine.ops import LessonAddOp
from engine.records import Scope
from engine.storage import WriteContext

#: The rule names the core's built-in set-aside rules gave mail before the assistant's sorting placed it.
BUILT_IN_RULES = ("Automated notices", "Bulk mail", "Promotions and social")
_WRITE = WriteContext(actor="pm", trust="trusted", op="sorting.lesson")


def set_aside_by_sorting(mark: dict[str, Any] | None) -> bool:
    """Whether a set-aside mark came from the assistant's sorting or a built-in rule, not from the person or their own
    rule: only those are corrections of the sorting."""
    return bool(mark) and (mark.get("by") == "assistant" or mark.get("rule") in (RULE, *BUILT_IN_RULES))


def _who(cfg: Any, address: str) -> str:
    """The sender as a lesson names it: their domain when anyone may have a rule for it, else the address."""
    return set_aside.offerable_domain(address, cfg) or address


def lesson_text(who: str, teaches: str) -> str:
    """The lesson's words. `teaches` is "work" (it was brought in) or a section the person set it aside as."""
    if teaches == "work":
        return f"Mail from {who} matters to you: read what it says before setting it aside as sales or a notice."
    word = "sales mail" if teaches == "sales" else "an automatic notice"
    return f"Mail from {who} doesn't need you: set it aside as {word}."


def teach(ws: Any, store: Any, cfg: Any, snapshot_id: str, teaches: str) -> str | None:
    """`teach_in` in a transaction of its own."""
    with store.transaction() as tx:
        return teach_in(ws, store, tx, cfg, snapshot_id, teaches)


def teach_in(ws: Any, store: Any, tx: Any, cfg: Any, snapshot_id: str, teaches: str) -> str | None:
    """Add the sorting lesson one correction of this message teaches, in the app's own words, in the correction's own
    transaction. Returns the id of the lesson (a new one, or the one it merged into), or None when learning is off or
    the sender isn't known."""
    knowledge_cfg = cfg.dispatch.knowledge
    snap = tx.get("snapshot", snapshot_id)
    if not knowledge_cfg.learn or snap is None:
        return None
    address = set_aside.address_of(snap, ws)
    if not address:
        return None
    standing = knowledge.Standing(
        person=False,
        pm=People(store, cfg).pm,
        origin="assistant",
        trust="trusted",  # the app's own words about a sender the person chose for, with only the address put in
        source=None,
        request=None,
        # The mailbox the message was read from: what is learned from it stays with that mailbox's side, and with that
        # mailbox alone when no side places it.
        watch=snap.data.get("source"),
        now=store.clock(),
        hold_days=knowledge_cfg.discards_hold_days,
        alike=1.0,  # two senders' lessons differ by the sender alone, so only the same words are the same
        corrected=True,
        app_worded=True,
        cfg=cfg,
    )
    who = _who(cfg, address)
    op = LessonAddOp(text=lesson_text(who, teaches), applies_to=Scope(task_kinds=[KIND]))
    before = {lesson_text(who, each) for each in ("work", "sales", "notice")} - {op.text}
    made = knowledge.apply(tx, op, _WRITE, standing)[0]["id"]
    # The person's latest word about a sender stands alone: what an earlier press taught about them, on mail of the
    # same side (or of this mailbox, when no side places it), ends.
    for stored in tx.list("lesson"):
        d = stored.data
        if d["status"] != "active" or not d.get("activated") or d["text"] not in before:
            continue
        watch = (d.get("evidence") or {}).get("watch")
        side = provenance.sides_of_source(tx, cfg, watch) if watch else None
        if watch == standing.watch or (side and side == provenance.sides_of_source(tx, cfg, standing.watch)):
            tx.update("lesson", stored.id, {"status": "retired"}, _WRITE, read_version=stored.version)
    return made
