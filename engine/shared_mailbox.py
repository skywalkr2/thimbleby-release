"""Who wrote a message that came from an address several people share (design 6.7, "Show it and ask").

An address that two entries hold doesn't say which of them wrote. A message from it that carries the name of one of them
is theirs; any other asks who wrote it, as mail from someone unknown does (`engine/whose.py`). The answer about an
unknown sender is kept as their address, so what they send next is filed with no question. Here the address is
everybody's already, so the answer is kept on the messages it was about: the next one from the mailbox asks again."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from engine import likely_same, sides, whose, whose_answers
from engine.names import People
from engine.storage import StoreError


def answer(
    store: Any,
    cfg: Any,
    key: str,
    *,
    person: str | None = None,
    name: str | None = None,
    business: bool = False,
    on: list[str] | None = None,
    ws: Any = None,
    now: datetime | None = None,
    distinct: bool = False,
) -> whose.Answered:
    """The person's answer to a question about who something is from: `whose.answer`, but for who wrote from a shared
    address, which is kept on the messages and never changes whose address it is."""
    ask = whose.find(store, cfg, key)
    people = People(store, cfg)
    if business or not ask.unknown or not ask.address or not people.sharing(ask.address):
        return whose.answer(
            store, cfg, key, person=person, name=name, business=business, on=on, ws=ws, now=now, distinct=distinct
        )
    return _wrote(store, cfg, ask, people, person, " ".join((name or "").split()), on or [], distinct, now)


def _wrote(
    store: Any,
    cfg: Any,
    ask: whose.Ask,
    people: People,
    person: str | None,
    new_name: str,
    on: list[str],
    distinct: bool,
    now: datetime | None,
) -> whose.Answered:
    from engine import people_to_add
    from engine.applier import apply_as_person, contact_kind
    from engine.dispatcher import signal

    view = store.read()
    names, chosen = sides.side_names(view, cfg), list(dict.fromkeys(on))
    if any(s not in sides.side_ids(view, cfg) for s in chosen):
        raise StoreError("that isn't one of your sides")
    if ask.about == "new" and not person and chosen:
        new_name = new_name or ask.name
    if bool(person) == bool(new_name):
        raise StoreError("say who it is from: someone you know, or a new name")
    if person and (person not in people.records or person == people.pm):
        raise StoreError("that isn't someone on file")
    apart = likely_same.someone_else(store, cfg, new_name, distinct=distinct) if new_name else []
    # With no address to keep, the messages themselves say who they are from.
    ops, who = whose._kept_on_person(view, cfg, people, replace(ask, address="", name=""), person, new_name, None)
    if new_name:
        if apart:
            ops[0]["not_same_as"] = apart
        if (email := contact_kind(cfg, "email")) is not None:
            ops.insert(1, {"op": "person.contact", "person": who, "kind": email, "value": ask.address})
    held = sides.sides_of_person(view, cfg, people, person) if person else []
    ops += [{"op": "person.join", "id": who, "side": s} for s in chosen if s not in held]
    chosen = held + [s for s in chosen if s not in held]
    side, filed = (chosen[0], whose._apart(view, cfg, people, ask, chosen[0])) if len(chosen) == 1 else (None, [])
    if side is not None:
        reason = whose._reason("people", side, person=who)
        ops += whose._file(view, cfg, whose._with(ask, filed), side, reason)
    shown = new_name or people.records[who]["full_name"]
    said = sides.word(cfg, f"whose.summary.{'filed' if filed else 'known'}")
    said = said.format(name=shown, side=names.get(side or "", ""))
    change = apply_as_person(store, cfg, ops, said, all_or_nothing=True, edit_signals="none")
    if new_name:
        who = people_to_add.person_made(store.read(), change)["person"]
    note = {"kind": whose_answers.SIGNAL_KIND, "about": ask.about, "person": who, "sides": [], "side": side}
    note |= whose_answers.added(store.read(), change, who).note()
    refs = [who, *(i.id for i in ask.items)]
    signal(store, "suggestion_chosen", refs, note=json.dumps(note), now=now or datetime.now(UTC), changeset=change)
    return whose.Answered(change, who, len(filed), side)
