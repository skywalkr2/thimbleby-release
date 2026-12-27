"""How what the assistant learned is matched and counted (design 6.22): what makes two entries one, when something is
close to what the person took out, where an entry came from, how many messages it was seen in, and which entries an
earlier version left waiting (`every_waiting`, which `engine.settle_learned` gives their end).

Plain functions over a read of the records, with no AI.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from engine import knowledge, mail_reach, provenance
from engine.cleaning import normalize
from engine.records import Scope
from engine.storage.store import id_number

#: Every kind a proposal can be: the four kinds of knowledge and standing rules.
KINDS: tuple[str, ...] = (*knowledge.KINDS, "rule")
#: The ops that teach something, with the kind of entry each makes.
ADDS = {op: kind for op, kind in knowledge.OP_KIND.items() if op.endswith(".add")} | {"rule.add": "rule"}
#: Where a proposal came from, for the line on Today: an input, or one of the person's corrections.
FROM_INPUT, FROM_CORRECTION = "input", "correction"
#: The task kinds whose proposals come from the person's corrections.
CORRECTION_TASKS: tuple[str, ...] = ("learn-correction",)
#: The reasons a proposal is kept as discarded without the person having said no to its wording.
NEAR_DISCARD_REASON = "Close to one you took out"
ASKED_REASON = "You were already asked about this"
#: Why what a message says, which may be more than what something is, is neither used nor asked about yet.
SEEN_ONCE_REASON = "One message said this, and it isn't clear enough to use"
#: The same once another message said it too, and why a message's other meaning for a word in use is not used.
SAID_MORE_REASON = "More than one message said this, and it isn't clear that it only says what something is"
OTHER_MEANING_REASON = "It says something else than what is in use for the same word"
#: Why who handles a kind of work, read from a message, is kept on record and not used: a to-do with no owner asks.
MENTIONED_REASON = "A message said this. You are asked only when something has nobody to do it"


def _at(stamp: Any) -> datetime | None:
    if not stamp:
        return None
    moment = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


# ---- what an entry is about ------------------------------------------------------------------------------------------


def at_of(stamp: Any) -> datetime:
    """A stored time as a moment with a zone."""
    moment = _at(stamp)
    if moment is None:
        raise ValueError("there is no time")
    return moment


def _norm(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", normalize(str(text or ""))))


def subject_of(kind: str, data: dict[str, Any]) -> str:
    """What an entry is about, in normalized words: a glossary entry's term, a routing entry's topic and who it
    names, a style note's audience and observation, a lesson's or rule's wording."""
    if kind == "glossary_entry":
        routine = data.get("routine")
        if routine:
            # A slot is the same slot by its label and its times: the same label at another time is another routine.
            return _norm(f"{data.get('term')} {' '.join(routine['days'])} {routine['start']} {routine['end']}")
        return _norm(data.get("term"))
    if kind == "routing_entry":
        who = data.get("person") or data.get("team") or ""
        return _norm(f"{data.get('topic')} {who} {'never' if data.get('negative') else ''}")
    if kind == "style_note":
        return _norm(f"{data.get('audience')} {data.get('observation')}")
    return _norm(data.get("text"))


def similarity(a: str, b: str) -> float:
    """How alike two normalized subjects are: the share of their words they have in common."""
    wa, wb = set(a.split()), set(b.split())
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def _same_subject(one: str, two: str, alike: float) -> bool:
    """Whether two normalized subjects are the same, or at least `alike` of their words are shared."""
    return one == two or (alike < 1 and similarity(one, two) >= alike)


#: The longest a word may be, with this many digits in it, before it reads as an identifier of one item.
_ID_LENGTH, _ID_DIGITS = 9, 6


def single_value(text: Any) -> bool:
    """Whether a piece of what was learned is a value from one item (a tracking number, an order or account number)
    rather than something that holds for the next one. Such a value is a fact about that item, never a lesson."""
    return any(
        len(word) >= _ID_LENGTH and sum(c.isdigit() for c in word) >= _ID_DIGITS
        for word in re.findall(r"[A-Za-z0-9]+", str(text or ""))
    )


#: The most words a term may have, and the most characters: more than that is a sentence or a subject line.
_TERM_WORDS, _TERM_CHARS = 4, 40
_DATE_LIKE = re.compile(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b|\b(?:re|fwd?):", re.IGNORECASE)


def junk_term(term: Any) -> str | None:
    """Why a word proposed from incoming material is no word the person would use, or None: a mail subject line, a
    sentence, a date or a value from one item (a tracking or order number) is a fact about that item, never a term."""
    text = " ".join(str(term or "").split())
    if single_value(text) or _DATE_LIKE.search(text):
        return "a date or a number from one item is a fact about that item, not a word to learn"
    if len(text.split()) > _TERM_WORDS or len(text) > _TERM_CHARS or any(c in text for c in ":;,\n"):
        return "a sentence or a subject line is not a word to learn: propose the term itself, or nothing"
    return None


_AMOUNT = re.compile(r"[$\u20ac\u00a3\u00a5]\s?\d|\b\d+[.,]\d{2}\s?(?:usd|eur|gbp|dollars?|euros?)\b", re.IGNORECASE)
_MONTH_DAY = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b",
    re.IGNORECASE,
)


def junk_meaning(text: Any, meaning: Any, quote: Any) -> str | None:
    """Why what a word proposed from incoming material is said to mean is a fact about one item rather than a meaning,
    or None: a date or an amount from one message, or the message's own sentence copied as the entry, says what happened
    once, not what the word means the next time."""
    said = " ".join(f"{text or ''} {meaning or ''}".split())
    if _AMOUNT.search(said) or _MONTH_DAY.search(said) or _DATE_LIKE.search(said):
        return "a date or an amount from one message is a fact about that message: say what the word means, without it"
    copied = " ".join(str(quote or "").split()).lower().rstrip(".!? ")
    if len(copied.split()) >= _TERM_WORDS and copied in {
        " ".join(str(part or "").split()).lower().rstrip(".!? ") for part in (text, meaning)
    }:
        return "the message's own sentence is not what a word means: say what the word means in a few words of your own"
    return None


def evidence_keys(view: Any, data: dict[str, Any]) -> set[tuple[str, str]]:
    """The different messages an entry's evidence comes from, each as one key: the sender's address when it is known,
    else the source record, else the request. The same message cited again, or the same sender in several messages,
    is one."""
    from engine import filing

    keys: set[tuple[str, str]] = set()
    for evidence in (data.get("evidence"), *(data.get("more_evidence") or [])):
        evidence = evidence or {}
        source = evidence.get("source")
        if source is None and evidence.get("request"):
            request = view.get("request", evidence["request"])
            source = request.data.get("source") if request is not None else None
        if source is not None:
            sender = filing.sender_of(view, {"source": source})
            keys.add(("sender", sender) if sender else ("source", str(source)))
        elif evidence.get("request"):
            keys.add(("request", str(evidence["request"])))
    return keys


def _reach_of(view: Any, cfg: Any, data: Any) -> frozenset[str] | None:
    """The sides an entry's data is tied to (None when general), as `provenance.knowledge_sides` reads them."""
    from types import SimpleNamespace

    return provenance.knowledge_sides(view, cfg, SimpleNamespace(data=data))


def same_reach(view: Any, cfg: Any, one: Any, two: Any) -> bool:
    """Whether two entries reach the same sides: both general, or tied to the same sides. Two entries on different
    sides never say the same thing, however alike their words: similarity never joins them. With no `cfg`, or fewer
    than two sides, nothing is kept apart."""
    if cfg is None or not provenance.has_sides(view, cfg):
        return True
    return _reach_of(view, cfg, one) == _reach_of(view, cfg, two)


def _says_it_for(one: dict[str, Any], two: dict[str, Any]) -> bool:
    """Whether an entry already covers the mail another is for: it is for any mail, or for the same sender's."""
    return not one.get("mail") or mail_reach.same_sender(one.get("mail"), two.get("mail"))


def corroboration(view: Any, data: dict[str, Any], cfg: Any = None) -> int:
    """How many different messages agree on an entry: its own evidence and what was merged into it. With `cfg` and
    more than one side, only evidence from the entry's own sides counts: another side's agreement is not agreement
    (the entry's own sides are those its first evidence, project and scope name)."""
    if cfg is None or not provenance.has_sides(view, cfg):
        return len(evidence_keys(view, data))
    own = _reach_of(view, cfg, {k: v for k, v in data.items() if k != "more_evidence"})
    kept = {k: v for k, v in data.items() if k not in ("evidence", "more_evidence")}
    keys: set[tuple[str, str]] = set()
    for item in (data.get("evidence"), *(data.get("more_evidence") or [])):
        if not item:
            continue
        theirs = _reach_of(view, cfg, {**kept, "applies_to": {}, "project": None, "evidence": item})
        if theirs == own or (own is not None and theirs is not None and theirs <= own):
            keys |= evidence_keys(view, {"evidence": item})
    return len(keys)


def scopes_overlap(a: dict[str, Any] | Scope, b: dict[str, Any] | Scope) -> bool:
    """Whether two targets can apply to the same work: their task kinds, people and projects each share something,
    where an empty list of task kinds or people means all of them."""
    one = a if isinstance(a, Scope) else Scope.model_validate(a or {})
    two = b if isinstance(b, Scope) else Scope.model_validate(b or {})
    if one.task_kinds and two.task_kinds and not set(one.task_kinds) & set(two.task_kinds):
        return False
    if one.people and two.people and not set(one.people) & set(two.people):
        return False
    everywhere_one, everywhere_two = one.scope == "workspace", two.scope == "workspace"
    if everywhere_one and everywhere_two:
        return True
    if everywhere_one:
        return bool(set(two.projects) - set(one.except_))
    if everywhere_two:
        return bool(set(one.projects) - set(two.except_))
    return bool(set(one.projects) & set(two.projects))


# ---- duplicates and near-discards ------------------------------------------------------------------------------------


def duplicate_of(
    view: Any, kind: str, data: dict[str, Any], *, own_id: str | None = None, alike: float = 1.0, cfg: Any = None
) -> Any | None:
    """The proposed or active entry of this kind that says the same thing over an overlapping target, if any; an
    active one first, then the oldest. `own_id` names an entry that is not its own duplicate (one asking which other
    entry it would merge with). With `alike` below 1, words that are nearly the same count as the same thing. With
    `cfg`, the two must also reach the same sides (`same_reach`)."""
    subject = subject_of(kind, data)
    if not subject:
        return None
    found = [
        s
        for s in view.list(kind)
        if s.id != own_id
        and s.data.get("status") in ("active", "proposed")
        and _same_subject(subject, subject_of(kind, s.data), alike)
        and scopes_overlap(s.data.get("applies_to") or {}, data.get("applies_to") or {})
        and _says_it_for(s.data, data)
        and same_reach(view, cfg, s.data, data)
    ]
    found.sort(key=lambda s: (s.data["status"] != "active", id_number(s.id) or 0))
    return found[0] if found else None


def _signals(view: Any, kinds: tuple[str, ...]) -> list[Any]:
    return [s for s in view.list("signal") if s.data["kind"] in kinds]


def _decisions(view: Any) -> dict[str, tuple[str, datetime]]:
    """For each entry the person took out (said is wrong, stopped using, discarded) or set aside with "just this time",
    the last of those they did and when. Undoing one records nothing, so the last signal on an entry is what it stands
    for while it is out of use."""
    found: dict[str, tuple[str, datetime]] = {}
    ordered = sorted(
        _signals(view, ("discarded", "just_this_time", "retired")),
        key=lambda s: (str(s.data["at"]), id_number(s.id) or 0),
    )
    for s in ordered:
        moment = _at(s.data["at"])
        if moment is not None:
            for ref in s.data.get("refs", []):
                found[ref] = (s.data["kind"], moment)
    return found


def taken_out(
    view: Any,
    kind: str,
    data: dict[str, Any],
    now: datetime,
    days: int,
    alike: float,
    cfg: Any = None,
    *,
    corrected_at: datetime | None = None,
) -> Any | None:
    """An entry of this kind the person took out that this one says again, over an overlapping target, if any: the same
    words however long ago, or words alike enough (`alike`, 0 to 1) in the last `days` days. The same term with another
    meaning is not the same words. An entry set aside with "just this time" is not one: the person said it was right,
    only not a pattern yet. With `corrected_at`, what the person took out before that is no answer to it."""
    subject = subject_of(kind, data)
    if not subject:
        return None
    since = now - timedelta(days=days)
    decided = _decisions(view)
    for stored in view.list(kind):
        d = stored.data
        last = decided.get(stored.id)
        if d.get("status") not in ("discarded", "retired") or last is None or last[0] == "just_this_time":
            continue
        if corrected_at is not None and last[1] < corrected_at:
            continue
        theirs = subject_of(kind, d)
        same = theirs == subject or (last[1] >= since and similarity(theirs, subject) >= alike)
        if (
            same
            and not knowledge.disagrees(kind, d, data)
            and scopes_overlap(d.get("applies_to") or {}, data.get("applies_to") or {})
            and (not data.get("mail") or _says_it_for(d, data))
            and same_reach(view, cfg, d, data)
        ):
            return stored
    return None


def declined(view: Any, kind: str) -> list[tuple[Any, datetime]]:
    """What a held step would have taught of this kind that the person said no to, oldest no first: each as an entry
    (its change's id, the step's own fields, `source` for the input it came from) and when they said it."""
    found = []
    for signal in _signals(view, ("held_declined",)):
        name = str(signal.data.get("note") or "").partition(":")[0]
        moment = _at(signal.data["at"])
        changeset = view.get("changeset", signal.data.get("changeset") or "") if ADDS.get(name) == kind else None
        if changeset is None or moment is None:
            continue
        request = view.get("request", changeset.data.get("request") or "")
        source = request.data.get("source") if request is not None else None
        for outcome in changeset.data.get("ops") or []:
            op = outcome.get("op") or {}
            # A step used and then undone was never a no: only one that was held keeps why it was.
            if op.get("op") == name and outcome.get("status") == "undone" and outcome.get("held_reason"):
                found.append((SimpleNamespace(id=changeset.id, data={**op, "source": source}), moment))
    return sorted(found, key=lambda each: each[1])


#: How a discarded proposal's kind reads in the note beside an input it came from.
DISCARDED_WORDS = {"lesson": "lesson", "glossary_entry": "glossary", "routing_entry": "routing", "style_note": "style"}


def discarded_inputs(view: Any) -> dict[str, tuple[str, datetime]]:
    """For each input the person said no to learning from (they took the entry out, or declined the step that would have
    taught it; not one set aside as close to an earlier no), the kind of entry and the latest day of the no. An input is
    named by the entry's evidence: the source itself, or the request whose work made it."""
    decided = _decisions(view)
    found: dict[str, tuple[str, datetime]] = {}
    for kind in knowledge.KINDS:
        for stored in view.list(kind):
            last = decided.get(stored.id)
            if stored.data.get("status") != "discarded" or last is None or last[0] != "discarded":
                continue
            for evidence in (stored.data.get("evidence"), *(stored.data.get("more_evidence") or [])):
                source = (evidence or {}).get("source")
                if source is None and (evidence or {}).get("request"):
                    request = view.get("request", evidence["request"])
                    source = request.data.get("source") if request is not None else None
                if source is not None and (source not in found or found[source][1] < last[1]):
                    found[source] = (kind, last[1])
        for no, when in declined(view, kind):
            source = no.data["source"]
            if source is not None and (source not in found or found[source][1] < when):
                found[source] = (kind, when)
    return found


def discarded_routing(
    view: Any, topic: str, person: str | None, team: str | None, negative: bool, share: float
) -> tuple[Any, datetime] | None:
    """The routing the person took out or said no to that this routing matches, with the day, if any: it names the same
    person or team, says the same thing (who does, or doesn't, answer), and its topic shares at least `share` of its
    words with this one (`knowledge_section.topic_share`). The latest such discard when there are several."""
    from engine.knowledge_section import topic_share

    decided = _decisions(view)
    gone = [
        (stored, last[1])
        for stored in view.list("routing_entry")
        if stored.data.get("status") == "discarded"
        and (last := decided.get(stored.id)) is not None
        and last[0] == "discarded"
    ]
    found: tuple[Any, datetime] | None = None
    for stored, when in [*gone, *declined(view, "routing_entry")]:
        d = stored.data
        same_who = (person is not None and d.get("person") == person) or (team is not None and d.get("team") == team)
        says_the_same = same_who and bool(d.get("negative")) == negative and topic_share(d["topic"], topic) >= share
        if says_the_same and (found is None or found[1] < when):
            found = (stored, when)
    return found


# ---- where a proposal came from --------------------------------------------------------------------------------------


def tag_of(view: Any, kind: str, stored: Any, creations: dict[str, tuple[str | None, str | None]] | None = None) -> str:
    """Whether a proposal came from one of the person's corrections (it cites the signal, or the request that wrote
    it was a learning run on a correction) or from an input."""
    data = stored.data
    evidence = data.get("evidence") or {}
    if evidence.get("signal") or data.get("signal") or data.get("origin") == "person":
        return FROM_CORRECTION
    request_id = evidence.get("request")
    if request_id is None and creations is not None:
        request_id = creations.get(stored.id, (None, None))[1]
    request = view.get("request", request_id) if request_id else None
    if request is not None and request.data.get("task") in CORRECTION_TASKS:
        return FROM_CORRECTION
    return FROM_INPUT


@dataclass(frozen=True)
class Proposal:
    kind: str
    stored: Any
    came_from: str  # input or correction


def _offered(kind: str, stored: Any) -> bool:
    """Whether a waiting entry is something to offer: a lesson that is only a value from one item never is."""
    return not (kind == "lesson" and single_value(stored.data.get("text")))


def every_waiting(view: Any, *, alike: float = 1.0, cfg: Any = None) -> list[Proposal]:
    """Every entry in the status `proposed`, oldest first, each with where it came from. A lesson that is only a value
    from one item is left out, and proposals of one kind that say nearly the same thing over the same work (at least
    `alike` of their words shared, and, with `cfg`, reaching the same sides) are one: the oldest."""
    found: list[Proposal] = []
    for kind in KINDS:
        waiting = [
            s
            for s in view.shared_valued(kind, "status", ("proposed",))
            if s.data.get("status") == "proposed" and _offered(kind, s)
        ]
        if not waiting:
            continue
        creations = view.creations(kind) if hasattr(view, "creations") else None
        kept: list[Any] = []
        for s in sorted(waiting, key=lambda s: id_number(s.id) or 0):
            subject = subject_of(kind, s.data)
            if not any(
                _same_subject(subject, subject_of(kind, k.data), alike)
                and scopes_overlap(k.data.get("applies_to") or {}, s.data.get("applies_to") or {})
                and same_reach(view, cfg, k.data, s.data)
                for k in kept
            ):
                kept.append(s)
        found += [Proposal(kind, s, tag_of(view, kind, s, creations)) for s in kept]
    found.sort(key=lambda p: (str(p.stored.data.get("learned_at") or ""), p.stored.id))
    return found
