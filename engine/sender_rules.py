"""The standing rules that say where a sender's mail goes (design 6.32).

Such a rule holds the sender's address and the id of the side as fields (`Rule.sender`, `Rule.side`), and is found by
them, so neither its wording nor the side's name decides whether it applies. Its sentence names the side for the person
to read: a rename of the side rewrites it in the same change (`restate`), and new words the person saves for the rule
give it the address and the side they name (`reworded`), so what it says and what it does never differ. `move_stored`
gives a rule from before the fields theirs, once, from its name and its words.
"""

from __future__ import annotations

import re
from typing import Any

from engine import sides
from engine.storage import WriteContext

_MOVE = WriteContext(actor="engine", trust="trusted", op="migrate.sender_rules")
#: How the name of a rule made here starts (`_name`).
PREFIX = "filing-"
_NAME_CHARS = 80
_ADDRESS = re.compile(r"[^\s<>\"'(),;:]+@[^\s<>\"'(),;:]+\w")


def words(cfg: Any, sender: str, side_name: str) -> str:
    """The sentence a rule about a sender is shown as."""
    return sides.word(cfg, "filing.rule_text").format(sender=sender, side=side_name)


def _name(sender: str, side: str) -> str:
    return re.sub(r"[^a-z0-9._/-]+", "-", f"{PREFIX}{sender}-{side}".lower())[:_NAME_CHARS]


def about(view: Any, sender: str) -> list[Any]:
    """Every rule about this address, whatever its status."""
    address = sender.strip().lower()
    return [r for r in view.list("rule") if address and r.data.get("sender") == address]


def side_of(view: Any, cfg: Any, sender: str) -> str | None:
    """The one side the rules in use send this address's mail to; None with no such rule, or when they disagree."""
    there = set(sides.side_ids(view, cfg))
    found = {r.data["side"] for r in about(view, sender) if r.data["status"] == "active"} & there
    return found.pop() if len(found) == 1 else None


def in_use(view: Any, sender: str, side: str) -> list[Any]:
    """The rules in use that send this address's mail to this side."""
    return [r for r in about(view, sender) if r.data["status"] == "active" and r.data["side"] == side]


def steps(
    view: Any, cfg: Any, sender: str, side: str, *, said: str, answered: bool, person: str | None, now: str
) -> list[dict[str, Any]]:
    """The steps that make a sender's mail go to a side, as the person's own change; none when a rule in use says so.
    `answered`: the person said so themselves, which puts back a rule they took out earlier. Without it (their moves
    state it) a rule they took out stays out. A rule in use that sends the same mail to another side stops, so two
    never disagree. `said` is the key of the words that say where the rule came from."""
    from engine import knowledge

    if in_use(view, sender, side):
        rule: list[dict[str, Any]] = []
    elif earlier := [r for r in about(view, sender) if r.data["side"] == side]:
        if not answered:
            return []
        back = earlier[-1]
        fields = knowledge.reuse_fields(back, person, now)
        record = {"kind": "rule", "id": back.id}
        rule = [{"op": "record.edit", "record": record, "fields": fields, "read_version": back.version}]
    else:
        name = _name(sender, side)
        taken = any(r.data["name"] == name for r in view.list("rule", include_deleted=True))
        rule = [
            {
                "op": "rule.add",
                "text": words(cfg, sender, sides.side_names(view, cfg).get(side, "")),
                "name": None if taken else name,
                "sender": sender,
                "side": side,
                "evidence": {"quote": sides.word(cfg, said)},
            }
        ]
    others = [r for r in about(view, sender) if r.data["status"] == "active" and r.data["side"] != side]
    return [*rule, *({"op": "rule.retire", "id": r.id} for r in others)]


def _renamed(cfg: Any, sender: str, text: str, was: str, name: str) -> str:
    """A rule's sentence with the side's name changed: the sentence it is given here whole, and one the person worded
    themselves where the name stands as words of its own, never inside an address."""
    if text == words(cfg, sender, was):
        return words(cfg, sender, name)
    if not was or was == name:
        return text
    return re.sub(rf"(?<![\w@.-]){re.escape(was)}(?![\w@-]|\.\w)", lambda _: name, text)


def restate(tx: Any, cfg: Any, side: str, was: str, name: str, w: WriteContext) -> None:
    """After a side is renamed, its rules about senders say the new name, in the same write, so Undo takes both back."""
    for rule in tx.list("rule"):
        if rule.data.get("side") != side:
            continue
        text = _renamed(cfg, rule.data["sender"], rule.data["text"], was, name)
        if text != rule.data["text"]:
            tx.update("rule", rule.id, {"text": text}, w, read_version=rule.version)


def _named_sides(called: dict[str, str], text: str) -> set[str]:
    """The sides a sentence names, by id: a name that stands as words of its own, never inside an address or inside a
    longer side's name. A name written in other letter case counts only when none is written as it is."""
    plain = _ADDRESS.sub(" ", text)
    for flags in (0, re.IGNORECASE):
        left, found = plain, set()
        for side, name in sorted(called.items(), key=lambda pair: -len(pair[1])):
            words_of = re.compile(rf"(?<![\w@.-]){re.escape(name)}(?![\w@-]|\.\w)", flags) if name else None
            if words_of is not None and words_of.search(left):
                found.add(side)
                left = words_of.sub(" ", left)
        if found:
            return found
    return set()


def reworded(view: Any, cfg: Any, rule: dict[str, Any], text: str) -> tuple[dict[str, str], str | None]:
    """What new words for a rule make of its address and its side, and why they can't stand when they name no one
    address or no one side. A rule that isn't about a sender becomes one only by the sentence such a rule has."""
    if not rule.get("sender"):
        return fields_of(view, cfg, text, None, None), None
    if exact := fields_of(view, cfg, text, None, None):
        return exact, None
    called = sides.side_names(view, cfg)
    senders = {a.lower() for a in _ADDRESS.findall(text)}
    if len(senders) != 1:
        return {}, sides.word(cfg, "filing.rule_needs_address").format(sender=rule["sender"])
    found = _named_sides(called, text)
    if len(found) != 1:
        return {}, sides.word(cfg, "filing.rule_needs_side").format(sides=", ".join(called.values()))
    return {"sender": senders.pop(), "side": found.pop()}, None


def one_side_only(tx: Any, rule_id: str, w: WriteContext) -> None:
    """After a rule in use got another address or side, the other rules in use that send the same mail elsewhere stop,
    in the same write, so two never disagree and Undo takes all of it back."""
    rule = tx.get("rule", rule_id).data
    if rule["status"] != "active" or not rule.get("sender"):
        return
    for other in about(tx, rule["sender"]):
        if other.id != rule_id and other.data["status"] == "active" and other.data["side"] != rule["side"]:
            tx.update("rule", other.id, {"status": "retired"}, w, read_version=other.version)


def stated(cfg: Any, name: str, text: str, called: dict[str, list[str]]) -> tuple[str, str, str] | None:
    """The address, the side and the name it uses for the side, of a rule that holds none of them as fields: read from
    the name `steps` gave it, else from its sentence. `called` is every name each side has or had. None when it is
    not such a rule, or fits several sides."""
    senders = list(dict.fromkeys(a.lower() for a in _ADDRESS.findall(text)))
    by_name = {(a, s) for a in senders for s in called if name == _name(a, s)}
    by_text = {(a, s): n for a in senders for s, names in called.items() for n in names if words(cfg, a, n) == text}
    found = by_name if len(by_name) == 1 else set(by_text)
    if len(found) != 1:
        return None
    sender, side = found.pop()
    changed = (n for n in called[side] if _renamed(cfg, sender, text, n, "") != text)
    used = by_text.get((sender, side)) or next(changed, "")
    return sender, side, used


def fields_of(view: Any, cfg: Any, text: str, sender: str | None, side: str | None) -> dict[str, str]:
    """The fields of a rule the person makes: the address and the side their answer or move gives, or those that their
    own sentence says when it is worded as such a rule is. Nothing for any other rule."""
    if sender and side in sides.side_ids(view, cfg):
        return {"sender": sender.strip().lower(), "side": str(side)}
    called = {s: [name] for s, name in sides.side_names(view, cfg).items()}
    fits = stated(cfg, "", text, called)
    return {"sender": fits[0], "side": fits[1]} if fits else {}


def _former(view: Any, side: str, name: str) -> list[str]:
    """The names a side had before its present one, newest first."""
    had = [e["before"] for e in view.ledger(kind="project", record_id=side, fields=["name"])]
    return [n for n in dict.fromkeys(reversed(had)) if isinstance(n, str) and n and n != name]


def move_stored(store: Any, cfg: Any) -> int:
    """Give each rule about a sender from before the fields its address and its side, and the side's present name in
    its sentence, once; later starts find none. Returns how many records changed."""
    view = store.read()
    todo = [r for r in view.list("rule") if not r.data.get("sender") and _ADDRESS.search(r.data.get("text") or "")]
    if not todo:
        return 0
    present = sides.side_names(view, cfg)
    called = {side: [name, *_former(view, side, name)] for side, name in present.items()}
    found = [(r, fits) for r in todo if (fits := stated(cfg, r.data["name"], r.data["text"], called))]
    if not found:
        return 0
    with store.transaction() as tx:
        for rule, (sender, side, used) in found:
            text = _renamed(cfg, sender, rule.data["text"], used, present[side])
            fields = {"sender": sender, "side": side, "text": text}
            tx.update("rule", rule.id, fields, _MOVE, read_version=rule.version)
    return len(found)
