"""Facts that replace one another (design 6.22), and how a fact the person told is said back to them (design 6.19).

A fact says which fact it replaces (`supersedes`). The older fact is never edited: what replaced it is worked out from
the newer fact, so undoing the newer fact brings the older one back with no second write to undo.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime
from typing import Any

from engine.storage import StoreError


def told_by_person(data: Mapping[str, Any], pm: str | None) -> bool:
    """Whether a fact is the person's own word: their note said it, or the message it came from is theirs. An inference
    they only confirmed rests on them too, but its words came from outside, so it isn't something they said."""
    if data.get("basis") == "said":
        return bool(pm) and data.get("said_by") == pm
    return data.get("basis") == "person" and data.get("trust", "trusted") == "trusted"


#: Words that make a first name after them part of a longer one, however they are written.
_TITLES = frozenset({"st", "saint", "mr", "mrs", "ms", "miss", "dr", "prof", "mt"})


def told_words(view: Any, cfg: Any, data: Mapping[str, Any], pm: str | None) -> str:
    """A fact's words as they are said back to the person who told it: where they name the person as the owner of
    something ("<name>'s daughter"), the word for "your" stands instead. The record keeps its own words, which others
    may read. A first name someone else on file has too is left as it is, and so is one that is part of a longer name
    ("Alex <name>'s birthday", "St <name>'s Church"): a first name is the person's only where it stands alone."""
    text = str(data["text"])
    me = view.get("person", pm) if pm else None
    if me is None or not told_by_person(data, pm):
        return text
    from engine.sides import word

    full = " ".join(str(me.data["full_name"]).split())
    first = " ".join(str(me.data.get("first_name") or "").split()) or full.split(" ")[0]
    shared = any(
        p.id != pm and str(p.data.get("full_name") or "").split()[:1] == [first]
        for p in view.shared_mentioning("person", first)
    )
    names = [full] if shared else [full, first]
    yours = word(cfg, "fact.your")

    def said(found: re.Match[str]) -> str:
        before = found.string[: found.start()].rstrip()
        last = re.search(r"(\w+)(\.?)$", before)
        title = last is not None and last[1].casefold() in _TITLES
        opens = not title and (not before or before[-1] in ".!?")
        if " " not in found[0][:-2] and (title or (not opens and last is not None and last[1][:1].isupper())):
            return found[0]
        return yours[:1].upper() + yours[1:] if opens else yours

    pattern = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{pattern})['’]s(?!\w)", said, text, flags=re.IGNORECASE)


def superseded_by(view: Any, fact_id: str) -> str | None:
    """The id of the fact that replaces this one, or None when it is still the latest word."""
    for stored in view.list("fact"):
        if stored.data.get("supersedes") == fact_id:
            return stored.id
    return None


def replaced_ids(facts: Iterable[Any], hide: Callable[[Mapping[str, Any]], bool] | None = None) -> set[str]:
    """The ids of the facts a reader finds replaced: each fact a stored fact replaces, counting only replacements the
    reader may see. A newer fact `hide` keeps from the reader replaces nothing for them, so the older fact stays where
    they look."""
    return {f.data["supersedes"] for f in facts if f.data.get("supersedes") and not (hide is not None and hide(f.data))}


def outside_replaces_trusted(view: Any, fact_id: str | None, own_words: bool) -> bool:
    """Whether a replacement must wait for the person: it does not come from the person's own words, and the fact it
    names is one they trust. Until they say yes both stand: the trusted fact stays where readers look, and the new
    one is only a claim on the line that asks them. A replacement of a fact that itself came from outside needs no
    one's yes."""
    if fact_id is None or own_words:
        return False
    older = view.get("fact", fact_id)
    return older is not None and older.data.get("trust", "trusted") == "trusted"


def check_replaces(tx: Any, fact_id: str | None) -> None:
    """Refuse a replacement that points at nothing, or at a fact something else already replaced."""
    if fact_id is None:
        return
    if tx.get("fact", fact_id) is None:
        raise StoreError(f"there is no fact {fact_id} to replace")
    newer = superseded_by(tx, fact_id)
    if newer is not None:
        raise StoreError(f"{fact_id} was already replaced by {newer}; replace that one instead")


def received_on(tx: Any, request_id: str | None, source_id: str | None, here: Any) -> date | None:
    """The day an input was received: its source's received time, else when the request was made; None when neither
    is known."""
    from engine.today import local_day

    source = tx.get("source", source_id) if source_id else None
    request = tx.get("request", request_id) if request_id else None
    for stored, field in ((source, "received_at"), (request, "created_at")):
        value = stored.data.get(field) if stored is not None else None
        if value:
            return local_day(datetime.fromisoformat(str(value)), here)
    return None
