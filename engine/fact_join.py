"""Facts on file that say the same thing, brought together in one step (design 6.19, `fact.join`).

One of them stays and the others are removed. Everything they rest on goes with the one that stays, each source marked
with the trust it had, and everything that named one that goes names the one that stays. One Undo puts all of it back.

Whether two facts mean the same is the assistant's to say. What is checked here is plain: they are on one side, each
is as it was read, none is a replaced fact or one that holds a password or code, no day, number, amount or address in
one differs from the other's, and the right one stays (`stays`): the person's own word, else the one kept first.

Plain functions over what is stored; nothing here calls AI."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from engine import facts, provenance, secret_marks, secrets_kept, sides
from engine.addresses import address_patterns, spans
from engine.document_dates import month_days
from engine.due_phrases import date_phrases
from engine.language_words import language_words
from engine.receipts import take_amounts
from engine.storage import StoreError, WriteContext

OP = "fact.join"
#: The one kind of work that may make the step (`engine/facts_tidy.py`); the person may make it too.
TASK = "tidy-facts"

#: What two facts hold beside their words that one of them would lose, or that says they are about different things.
_ALIKE = ("about", "event", "series", "on", "on_kind", "on_asks", "numbers", "reaches_children", "other_sender")
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>()\"']+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_NUMBER = re.compile(r"(?P<n>\d+(?:[.,:/-]\d+)*)(?:\s?(?:(?P<half>[ap])\.?m\b|(?P<share>%)))?", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+")
#: The days said from the day the words were written, beside the ones `date_phrases` finds.
_NEAR_DAYS = frozenset({"today", "yesterday", "tonight"})


# ---- what a fact's words state ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stated:
    """The values a fact's words state: each written day as month and day with the years given for it, the days said
    another way ("Monday", "tomorrow"), and the amounts, addresses and other numbers."""

    days: Mapping[tuple[int, int], frozenset[int]]
    near: frozenset[str]
    values: frozenset[tuple[str, str]]

    def agrees(self, other: Stated) -> bool:
        """Whether nothing one states differs from the other. A day given once with its year and once without is one
        day, and so is one given once with its weekday; anything one states and the other doesn't is a difference."""
        if self.values != other.values or self.days.keys() != other.days.keys():
            return False
        if any(mine and (theirs := other.days[day]) and mine != theirs for day, mine in self.days.items()):
            return False
        return self.near == other.near or (bool(self.days) and not (self.near and other.near))


def stated(text: str, cfg: Any) -> Stated:
    """The values a fact's words state."""
    return _stated(text, tuple(address_patterns(cfg.language)), _counting(cfg))


def _counting(cfg: Any) -> tuple[tuple[str, str], ...]:
    """The words that count or order, each with the number it stands for or itself."""
    numbers = {str(k).casefold(): str(v) for k, v in language_words(cfg.language, "due_number_words").items()}
    hints = language_words(cfg.language, "title_day_hint_words")
    ordering = {str(w).casefold(): str(w).casefold() for k in ("time", "which") for w in hints.get(k, [])}
    return tuple(sorted({**ordering, **numbers}.items()))


def _number(found: re.Match[str]) -> str:
    """A number as one way of writing it: "1,200" is 1200, and "4:00 pm" is 4 pm."""
    number = re.sub(r",(?=\d{3}(?!\d))", "", found["n"])
    if found["half"]:
        return f"{number.removesuffix(':00')} {found['half'].casefold()}m"
    return number + (found["share"] or "")


@lru_cache(maxsize=4096)
def _stated(text: str, patterns: tuple[str, ...], counting: tuple[tuple[str, str], ...]) -> Stated:
    values: set[tuple[str, str]] = set()

    def take(pattern: re.Pattern[str], words: str, name: str) -> str:
        values.update((name, m.group(0).rstrip(".,;:/").casefold()) for m in pattern.finditer(words))
        return pattern.sub(" ", words)

    rest = take(_LINK, text, "address")
    amounts, rest = take_amounts(rest)
    values |= {("amount", f"{currency} {value:g}") for currency, value in amounts}
    for start, end in reversed(spans(rest, list(patterns))):
        values.add(("address", " ".join(re.findall(r"\w+", rest[start:end].casefold()))))
    days: dict[tuple[int, int], frozenset[int]] = {}
    written, rest = month_days(rest)
    for month, day, year in written:
        days[month, day] = days.get((month, day), frozenset()) | ({year} if year else frozenset())
    near = {" ".join(p.casefold().split()) for p in date_phrases(rest)}
    spelled = dict(counting)
    words = [w.casefold() for w in _WORD.findall(rest)]
    near |= _NEAR_DAYS & set(words)
    values |= {("number", _number(m)) for m in _NUMBER.finditer(rest)}
    values |= {("number", spelled[w]) for w in words if w in spelled}
    return Stated(days, frozenset(near), frozenset(values))


# ---- the rules -------------------------------------------------------------------------------------------------------


def persons(view: Any, fact: Any, pm: str | None) -> bool:
    """Whether a fact is the person's: they said it, wrote it, edited it or answered with it."""
    noted = (fact.data.get("evidence") or {}).get("source") == "note" and fact.data.get("trust") == "trusted"
    if noted or facts.told_by_person(fact.data, pm):
        return True
    written = (r for r in view.ledger(kind="fact", record_id=fact.id) if r["actor"] == "pm")
    return any(str(r["op"]).partition("#")[0] not in ("undo", OP) for r in written)


def in_order(view: Any, found: Iterable[Any], pm: str | None) -> list[Any]:
    """Facts that may be one, the one that would stay first: the person's own, else the one kept first."""
    return sorted(found, key=lambda f: (not persons(view, f, pm), int(f.id.rpartition("-")[2])))


def home(view: Any, cfg: Any, fact: Any) -> Any:
    """Where a fact belongs: the side of its project, else the sides its source is read for."""
    if side := sides.side_of_project(view, cfg, fact.data.get("project")):
        return frozenset({side})
    return provenance.sides_of_data(view, cfg, {"source": fact.data.get("source")}) or frozenset()


def says_otherwise(known: str, new: str, cfg: Any) -> bool:
    """Whether a fact that is said to repeat another states a day, a number, an amount or an address the other doesn't.
    One that only leaves some out says less, and is still the same."""
    had, has = stated(known, cfg), stated(new, cfg)
    if has.values - had.values or has.days.keys() - had.days.keys():
        return True
    return any(years and had.days[day] and years - had.days[day] for day, years in has.days.items())


def secret_ids(store: Any, cfg: Any) -> frozenset[str]:
    """The facts that hold a password or a code, or that one the person keeps stands in."""
    held = {i for (kind, i), found in secrets_kept.read(store, cfg).by_record.items() if kind == "fact" and found}
    return frozenset(
        held | {str(r.data["stands_in"]) for r in store.read().list(secret_marks.KIND) if r.data.get("stands_in")}
    )


def differs(cfg: Any, a: Mapping[str, Any], b: Mapping[str, Any]) -> str | None:
    """What tells two facts apart for a plain rule, or None: a day, a number, an amount or an address in their words, or
    what they are kept with."""
    if any((a.get(k) or None) != (b.get(k) or None) for k in _ALIKE):
        return "they are kept for different days, numbers or records"
    if (a.get("basis") == "inferred") != (b.get("basis") == "inferred"):
        return "one of them was only worked out, and the other was said"
    if a.get("supersedes") and b.get("supersedes"):
        return "each of them took the place of an older fact"
    if not stated(a["text"], cfg).agrees(stated(b["text"], cfg)):
        return "a day, a number, an amount or an address in them differs"
    return None


def loses_reminder(kept: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Whether a reminder the person is waiting for would be gone with the fact that carries it."""
    return bool(other.get("remind_at")) and other["remind_at"] != kept.get("remind_at")


def problem(store: Any, cfg: Any, view: Any, op: Any) -> tuple[str, str] | None:
    """Why a join can't be made, as the check that refuses it and the reason in plain words; None when it can."""
    ids = [op.stays, *(g.id for g in op.goes)]
    if len(set(ids)) != len(ids):
        return "targets", "a fact is named twice"
    read = {op.stays: op.stays_version, **{g.id: g.read_version for g in op.goes}}
    found = {i: view.get("fact", i) for i in ids}
    if changed := [i for i, f in found.items() if f is None or f.version != read[i]]:
        return "record-changed", f"{', '.join(changed)} is gone or changed since it was read"
    kept, others = found[op.stays], [found[g.id] for g in op.goes]
    every = [kept, *others]
    if len({home(view, cfg, f) for f in every}) > 1 or len({f.data.get("project") for f in every}) > 1:
        return "targets", "the facts are on different sides or projects, and each stays where it is"
    if replaced := sorted(facts.replaced_ids(view.list("fact")) & set(ids)):
        return "targets", f"{', '.join(replaced)} was replaced by a newer fact already"
    if secret_ids(store, cfg) & set(ids):
        return "targets", "a fact that holds a password or a code is never joined"
    for n, one in enumerate(every):
        for other in every[n + 1 :]:
            if why := differs(cfg, one.data, other.data):
                return "targets", f"{other.id} and {one.id} both stay: {why}"
    if any(loses_reminder(kept.data, f.data) for f in others):
        return "targets", "one that would go reminds on a day the one that stays doesn't"
    pm = cfg.workspace.user.person
    own = [f.id for f in every if persons(view, f, pm)]
    if len(own) > 1:
        return "targets", f"{' and '.join(own)} are both the person's own, so nothing is joined"
    first = in_order(view, every, pm)[0].id
    if first != op.stays:
        return "targets", f"{first} is the one that stays: " + ("the person said it" if own else "it was kept first")
    return None


# ---- the change ------------------------------------------------------------------------------------------------------


def _rests_on(view: Any, fact: Any) -> list[dict[str, Any]]:
    """Every source of a fact, each with the trust it had."""
    data, trust = fact.data, fact.data.get("trust", "trusted")
    said = data.get("evidence") or {}
    source = next(
        (s for s in (said.get("source"), data.get("source")) if s and view.get("source", s) is not None), None
    )
    own = {"quote": said.get("quote"), "source": source}
    if source is None:
        # Nothing saved holds the words: the change that kept the fact says where they came from.
        made = next((r["changeset"] for r in view.ledger(kind="fact", record_id=fact.id) if r["changeset"]), None)
        own["changeset"] = made if made and view.get("changeset", made) is not None else None
    found = [own]
    for more in data.get("more_evidence") or []:
        held = view.get("source", more["source"]) if more.get("source") else None
        found.append({**more, "trust": more.get("trust") or (held.data["trust"] if held is not None else trust)})
    out = []
    for one in found:
        one = {k: v for k, v in one.items() if v is not None}
        if set(one) - {"trust"}:
            out.append({"trust": trust, **one})
    return out


def _with_sources(kept: Mapping[str, Any], more: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sources of the fact that stays with those of the others added, none of them twice."""
    out = [dict(e) for e in kept.get("more_evidence") or []]
    first = kept.get("evidence") or {}
    known = {(first.get("quote"), first.get("source"))} | {(e.get("quote"), e.get("source")) for e in out}
    for one in more:
        if (key := (one.get("quote"), one.get("source"))) not in known or key == (None, None):
            known.add(key)
            out.append(one)
    return out


def _said(evidence: Mapping[str, Any] | None) -> tuple[Any, Any]:
    return (evidence or {}).get("quote"), (evidence or {}).get("source")


def said_by_others(view: Any, rows: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The facts that undoing these ledger entries can't simply put back, since other messages say them too, each with
    the sources that are left: one these entries made, which a later message said again, and one a message said again
    whose first source was taken back since. With none left, the fact goes."""
    found: dict[str, list[dict[str, Any]]] = {}
    for fact_id in dict.fromkeys(r["record_id"] for r in rows if r["kind"] == "fact"):
        fact = view.get("fact", fact_id)
        if fact is None:
            continue
        mine = [r for r in rows if r["kind"] == "fact" and r["record_id"] == fact_id]
        first, more = fact.data.get("evidence"), list(fact.data.get("more_evidence") or [])
        if any(r["version"] == 1 for r in mine):
            if more:
                found[fact_id] = more
            continue
        before = [_said(e) for r in mine if r["field"] == "more_evidence" for e in r["before"] or []]
        added = [_said(e) for r in mine if r["field"] == "more_evidence" for e in r["after"] or []]
        if _said(first) in added and _said(first) not in before:
            found[fact_id] = more
    return found


def _reworded(view: Any, fact_id: str) -> bool:
    """Whether the person changed the fact's words themselves."""
    rows = view.ledger(kind="fact", record_id=fact_id, fields=["text"])
    return any(r["field"] == "text" and r["version"] > 1 and r.get("actor") == "pm" for r in rows)


def rest_on(tx: Any, fact_id: str, left: Sequence[dict[str, Any]], w: WriteContext) -> None:
    """A fact rests on the sources that are left, the first of them as its own; with none, it goes, unless the person
    put it in their own words since: then it is theirs and stays."""
    fact = tx.get("fact", fact_id)
    if not left and _reworded(tx, fact_id):
        return
    if not left:
        tx.delete("fact", fact_id, w, read_version=fact.version)
        return
    source = left[0].get("source")
    fields = {
        "evidence": {"quote": left[0].get("quote"), "source": source},
        "source": source or fact.data.get("source"),
        "more_evidence": list(left[1:]),
    }
    tx.update("fact", fact_id, fields, w, read_version=fact.version)


def apply(tx: Any, op: Any, store: Any, cfg: Any, w: WriteContext) -> list[dict[str, Any]]:
    """Make them one, inside the applier's transaction. Everything is looked at again there, so a fact that changed
    since it was read refuses the whole step."""
    from engine import person_same

    if said := problem(store, cfg, tx, op):
        raise StoreError(said[1])
    gone = [tx.get("fact", g.id) for g in op.goes]
    references = store.plugins.references()
    for other in gone:
        for found, fields in list(person_same.naming(tx, tx.models, references, other.id, op.stays, kind="fact")):
            if found.kind == "request" and found.data.get("task") == TASK:
                continue  # what the tidying looked at stays as it was
            if found.kind == "changeset" and found.id == w.changeset:
                continue  # the change that holds this very step, let in by a yes
            tx.update(found.kind, found.id, fields, w, read_version=found.version)
    kept = tx.get("fact", op.stays)
    changes: dict[str, Any] = {
        "more_evidence": _with_sources(kept.data, [e for f in gone for e in _rests_on(tx, f)]),
        "key": any(f.data.get("key") for f in (kept, *gone)),
        "supersedes": next((f.data["supersedes"] for f in (kept, *gone) if f.data.get("supersedes")), None),
    }
    changes = {k: v for k, v in changes.items() if v != kept.data.get(k)}
    if changes:
        tx.update("fact", kept.id, changes, w, read_version=kept.version)
    for other in gone:
        tx.delete("fact", other.id, w, read_version=tx.get("fact", other.id).version)
    return [{"kind": "fact", "id": i} for i in (op.stays, *(f.id for f in gone))]
