"""What is right instead, in the person's own words, after "That's wrong" (design 6.22, 7.18).

"That's wrong" takes an entry out at once and records the correction. The person may then say what is right, or leave
it. What they type is learned as their own words, in the entry's place: for the sender, the project or the side the
words name, else for the mail or the projects the entry itself was about. It belongs to the same correction, so undoing
"That's wrong" takes it back too.

Words that would give power (`learning_effects`: who something is sent to, an account, paying, deleting, closing, trust)
are read back in plain words first, with where they would apply, and used only once the person says yes to them. Plain
functions over the records, with no AI: the words are kept as they were typed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from engine import knowledge, learn, learning_effects, mail_reach, reversal
from engine.contacts import all_values
from engine.knowledge_section import projects_named_in
from engine.language_words import language_words
from engine.mail_addresses import name_and_address
from engine.storage import StoreError, WriteContext

#: The states "That's wrong" leaves an entry in, and the corrections it records.
_TAKEN_OUT = ("discarded", "retired")
_ADDRESS = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
#: What in the words is read back even when nobody is told to act: whom, what or where money and trust go to.
_READ_BACK = (
    learning_effects.ACCOUNT,
    learning_effects.ADDRESS,
    learning_effects.AMOUNT,
    learning_effects.PAYEE,
    learning_effects.TRUST,
    learning_effects.SPEND,
    learning_effects.SEND,
    learning_effects.DELETE,
    learning_effects.CLOSE,
)

#: The reason kept on an entry the person said was wrong.
WRONG_REASON = "Said to be wrong"

GONE = "That is in use again, so there is nothing to put in its place."
SAID = "You already said what is right instead."
EMPTY = "Type what is right instead."


@dataclass(frozen=True)
class Reach:
    """Where the person's words apply: the mail of one sender or conversation (none for any), and the scope."""

    mail: dict[str, Any] | None
    applies_to: dict[str, Any]


@dataclass(frozen=True)
class Answer:
    """What came of it: the change that keeps the words and the entry it made, or, when they give power and the person
    hasn't said yes to them yet, why, in words. `reach` is where they apply either way."""

    reach: Reach
    changeset: str | None = None
    entry: str | None = None
    why: str | None = None


def _said_of(name: str, words: str, leads: list[str]) -> bool:
    """Whether the words name this one as a sender: after a word such as "from", or as whose mail it is."""
    lead = "|".join(re.escape(w) for w in leads)
    called = rf"(?<!\w){re.escape(name)}"
    return bool(
        re.search(rf"{called}(?:'s|\u2019s)(?!\w)", words, re.IGNORECASE)
        or (lead and re.search(rf"(?<!\w)(?:{lead})\s+{called}(?!\w)", words, re.IGNORECASE))
    )


def _senders(view: Any) -> dict[str, set[str]]:
    """Each sender of the mail that was read, by address, with the names their mail and the people on file give."""
    found: dict[str, set[str]] = {}
    for snapshot in view.list("snapshot"):
        name, address = name_and_address(str((snapshot.data.get("message") or {}).get("sender") or ""))
        if address:
            called = " ".join(name.split()).strip("\"'")
            found.setdefault(address.strip().lower(), set()).update([called] if called else [])
    for person in view.list("person"):
        for address in all_values(person.data.get("how_to_reach")):
            if (key := str(address).strip().lower()) in found:
                found[key].add(person.data["full_name"])
    return found


def sender_named(view: Any, cfg: Any, words: str) -> str | None:
    """The address of the one sender the words name, by address, by the whole name or by a first name no other sender
    has; none when they name none or more than one."""
    leads = language_words(cfg.language, "sender_name_leads")
    # An address is a sender's only where the words say so: another one is where something goes.
    typed = {a.lower() for a in _ADDRESS.findall(words) if _said_of(a, words, leads)}
    if typed:
        return next(iter(typed)) if len(typed) == 1 else None
    senders = _senders(view)
    whole = {address for address, names in senders.items() if any(_said_of(name, words, leads) for name in names)}
    if not whole:
        firsts: dict[str, set[str]] = {}
        for address, names in senders.items():
            for parts in (name.split() for name in names):
                if len(parts) > 1 and len(parts[0]) > 2:
                    firsts.setdefault(parts[0].casefold(), set()).add(address)
        whole = {next(iter(a)) for first, a in firsts.items() if len(a) == 1 and _said_of(first, words, leads)}
    return next(iter(whole)) if len(whole) == 1 else None


def _own_mail(view: Any, cfg: Any, entry: Any) -> dict[str, Any] | None:
    """The mail the entry was about: what it is kept for, else the message it was learned from."""
    if entry.kind == "lesson" and entry.data.get("mail"):
        return dict(entry.data["mail"])
    evidence = entry.data.get("evidence") or {}
    signal = view.get("signal", evidence["signal"]) if evidence.get("signal") else None
    if signal is not None:
        return mail_reach.stored(learn.corrected_mail(view, cfg, signal.data)[0])
    if evidence.get("source"):
        return mail_reach.stored(mail_reach.of_item(view, cfg, {"source": evidence["source"]}))
    return None


def reach_of(store: Any, cfg: Any, entry: Any, words: str) -> Reach:
    """Where the person's words apply: to the sender, the projects or the side they name, else to the entry's own."""
    view = store.read()
    sender, named = sender_named(view, cfg, words), projects_named_in(view, words, cfg)
    if sender or named:
        mail = {"sender": sender, "messages": []} if sender else None
        return Reach(mail, {"scope": "projects", "projects": named} if named else {})
    applies = dict(entry.data.get("applies_to") or {})
    if entry.kind in ("lesson", "rule") and (mail := _own_mail(view, cfg, entry)):
        kept = applies.get("projects") if applies.get("scope") == "projects" else None
        return Reach(mail, {"scope": "projects", "projects": kept} if kept else {})
    if side := knowledge.default_reach(view, cfg, entry):
        # What was learned on one side stays on it.
        applies |= {"scope": "projects", "projects": [side]}
    return Reach(None, applies)


def _op(view: Any, entry: Any, words: str, reach: Reach, signal: str) -> dict[str, Any]:
    """The step that keeps the words: a word's meaning, what a reader wants, or a lesson."""
    data = entry.data
    if entry.kind == "glossary_entry":
        term = data["term"]
        said = {"text": f"{term}: {words}", "term": term, "meaning": words, "confidence": "confirmed"}
        return {"op": "glossary.add", **said, "project": data.get("project"), "applies_to": reach.applies_to}
    if entry.kind == "style_note" and reach.mail is None:
        said = {"text": words, "audience": data["audience"], "observation": words}
        return {"op": "style.add", **said, "applies_to": reach.applies_to}
    topic = f"{data['topic']}: " if entry.kind == "routing_entry" and data.get("topic") else ""
    was = " ".join(str(data.get("text") or data.get("name") or "").split())
    # It stands where the entry stood, under the correction that taught it.
    came = data.get("signal") or (data.get("evidence") or {}).get("signal") or signal
    more = {"signal": came, "mail": reach.mail, "instead_of": was or None}
    return {"op": "lesson.add", "text": f"{topic}{words}", "applies_to": reach.applies_to, **more}


def gives_power(cfg: Any, op: Mapping[str, Any]) -> str | None:
    """Why the person's words are read back before they are used, in words, or None when they only describe."""
    kind = knowledge.OP_KIND[op["op"]]
    reads = {"assistant": cfg.workspace.assistant_name, "postal": knowledge.postal_patterns(cfg)}
    found = learning_effects.power_in(kind, op, **reads)
    if found not in _READ_BACK and not learning_effects.needs_yes(kind, op, corrected=True, own=True, **reads):
        return None
    return knowledge.what_it_gives(found)


def say(store: Any, cfg: Any, entry_id: str, words: str, *, confirmed: bool = False) -> Answer:
    """Keep what the person says is right instead of an entry they took out with "That's wrong". Raises `StoreError`
    with the reason when there is nothing to put it in the place of."""
    from engine.applier import apply_as_person

    words = " ".join(words.split())
    if not words:
        raise StoreError(EMPTY)
    view = store.read()
    kind = knowledge.kind_of(entry_id) or "rule"
    entry = view.get(kind, entry_id)
    if entry is None or entry.data.get("status") not in _TAKEN_OUT:
        raise StoreError(GONE)
    signal = _correction(view, entry_id)
    if signal is None:
        raise StoreError(GONE)
    if any(_in_use(view, i) for i in signal.data.get("learned") or []):
        raise StoreError(SAID)
    reach = reach_of(store, cfg, entry, words)
    op = _op(view, entry, words, reach, signal.id)
    if not confirmed and (why := gives_power(cfg, op)) is not None:
        return Answer(reach, why=why)
    changeset = apply_as_person(store, cfg, [op], "Said what is right instead", note=words)
    made = store.read().get("changeset", changeset).data["ops"][0]["records"][0]["id"]
    with store.transaction() as tx:
        current = tx.get("signal", signal.id)
        learned = [*(current.data.get("learned") or []), made]
        write = WriteContext(actor="pm", trust="trusted", op="knowledge.right")
        tx.update("signal", signal.id, {"learned": learned}, write, read_version=current.version)
    return Answer(reach, changeset=changeset, entry=made)


def _correction(view: Any, entry_id: str) -> Any | None:
    """The newest "That's wrong" on an entry that wasn't taken back."""
    said = [
        s
        for kind in _TAKEN_OUT
        for s in view.find("signal", {"kind": kind})
        if entry_id in (s.data.get("refs") or []) and s.data.get("changeset") and reversal.live(s)
    ]
    return max(said, key=lambda s: (str(s.data["at"]), s.id), default=None)


def _in_use(view: Any, entry_id: str) -> bool:
    kind = knowledge.kind_of(entry_id)
    found = view.get(kind, entry_id) if kind else None
    return found is not None and found.data.get("status") == "active"
