"""What the kept to-do takes when another one that nearly repeats it is merged into it (design 6.32, 7.5).

Nothing the other one held is lost: what the kept one hasn't is taken over, what both can hold is joined (whom it was
promised to, who was told or chased, the quotes, the news), and where only one value can stand the kept one's does and
its notes say the other's. The day is the exception: a deadline is never pushed back, so the earlier one is taken, with
the words and the entry it came with and whether it is certain. A day that still has to be checked is never a
deadline, so it never replaces one that is certain.

Every field of an action is in one of the lists below. A field in none fails `tests/test_merged_todo.py`."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from engine import action_work, repeats
from engine.origin import from_outside, written_from_outside
from engine.today import zone
from engine.written_dates import day_words

#: The day and all that says where it came from: taken together, never apart.
DAY = ("due", "due_words", "due_check", "due_event", "due_by_person", "proposed_event")
#: The reply it owes: taken together.
REPLY = ("reply_owed", "replies_to", "asker", "reply", "reply_reviewed", "reply_from", "reply_needs")
#: What only one of the two can say, and the words the notes use for the other's.
ONE = {
    "remind_at": ("merged_reminder", "when"),
    "effort_minutes": ("merged_effort", "minutes"),
    "lead_days": ("merged_lead", "days"),
    "said_by": ("merged_said_by", "name"),
}
#: What both can hold.
JOINED = (
    "promised_to",
    "basis",
    "told",
    "followed_up",
    "news",
    "source",
    "asked_by_mail",
    "evidence",
    "also_said",
    "cant_wait",
)
#: Handled on their own: the repeat with its chain, the entry or series, the project with why, the offered draft, the
#: hold, and the work written for it, which goes along with its versions and requests (`action_work.carry_over`).
OWN_RULE = (
    "repeat",
    "occurrence_of",
    "repeat_day",
    "event",
    "series",
    "project",
    "filed_by",
    "draft_offer",
    "on_hold",
    "work",
    "notes",
)
#: What stays the other one's: its words (they go in the notes), who does it (the same people), its status and credit,
#: what was guessed about it and what an add-on keeps on it.
STAYS = (
    "id",
    "text",
    "owners",
    "status",
    "dropped_reason",
    "done_by",
    "reported_by",
    "by_kind",
    "secret_left_out",
    "stage",
    "ext",
)


#: The fields that hold somebody's words, taken over as they are.
WORDED = ("due_words", "reply", "repeat", "draft_offer", "evidence", "also_said", "news", "cant_wait")


def _draft_of(data: Mapping[str, Any]) -> dict[str, Any]:
    """The reply drafted on a to-do with what is said beside it: taken together, never apart."""
    return {
        "reply": data.get("reply"),
        "reply_reviewed": bool(data.get("reply_reviewed")),
        "reply_from": list(data.get("reply_from") or []),
        "reply_needs": data.get("reply_needs"),
    }


def taken(view: Any, cfg: Any, people: Any, kept: Any, other: Any) -> dict[str, Any]:
    """The fields the kept to-do gets from the one merged into it, its new notes among them."""
    words = cfg.language.messages
    mine, theirs = kept.data, other.data
    out: dict[str, Any] = {}
    said: list[str] = []
    was: list[str] = []

    def shown(day: Any) -> str:
        return day_words(date.fromisoformat(str(day)), words.date_format)

    def due_of(data: Mapping[str, Any]) -> str:
        return (words.merged_day_unsure if data.get("due_check") else words.merged_day).format(day=shown(data["due"]))

    if theirs.get("due"):
        if _day_of_other(mine, theirs):
            out |= {name: theirs.get(name) for name in DAY}
            out["due_check"], out["due_by_person"] = bool(theirs.get("due_check")), bool(theirs.get("due_by_person"))
            if mine.get("due"):
                was.append(due_of(mine))
        elif str(theirs["due"]) != str(mine["due"]):
            said.append(due_of(theirs))
        else:
            out |= {n: theirs[n] for n in ("due_words", "due_event") if theirs.get(n) and not mine.get(n)}
            if mine.get("due_check") and not theirs.get("due_check"):
                out["due_check"] = False
            if theirs.get("due_by_person") and not mine.get("due_by_person"):
                out["due_by_person"] = True

    if theirs.get("reply_owed"):
        if not mine.get("reply_owed"):
            out |= {name: theirs.get(name) for name in ("reply_owed", "replies_to", "asker")}
            if not mine.get("reply"):
                out |= _draft_of(theirs)
        elif theirs.get("asker") and theirs["asker"] != mine.get("asker"):
            said.append(words.merged_reply.format(name=people.name(theirs["asker"])))
    elif theirs.get("reply") and not mine.get("reply"):
        out |= _draft_of(theirs)

    for name, (key, slot) in ONE.items():
        value = theirs.get(name)
        if value is None or value == mine.get(name):
            continue
        if mine.get(name) is None:
            out[name] = value
            continue
        if name == "remind_at":
            value = datetime.fromisoformat(str(value)).astimezone(zone(cfg)).strftime(words.date_time_format)
        elif name == "said_by":
            value = people.name(value)
        said.append(getattr(words, key).format(**{slot: value}))

    if theirs.get("repeat"):
        if not mine.get("repeat"):
            # It goes on as the next of the same chain, so what ended before is still its past.
            chain = repeats.chain_of(other)
            out |= {"repeat": theirs["repeat"], "occurrence_of": chain, "repeat_day": theirs.get("repeat_day")}
        elif theirs["repeat"]["rule"] != mine["repeat"]["rule"]:
            said.append(words.merged_repeat.format(phrase=theirs["repeat"]["phrase"]))

    place = {n: theirs[n] for n in ("event", "series") if theirs.get(n)}
    if place and not (mine.get("event") or mine.get("series")):
        out |= place
    elif any(mine.get(n) != v for n, v in place.items()):
        kind, rid = next(iter(place.items()))
        found = view.get(kind, rid)
        if found is not None:
            said.append(words.merged_entry.format(title=found.data["title"]))

    if theirs.get("project") and not mine.get("project"):
        out |= {"project": theirs["project"], "filed_by": theirs.get("filed_by")}
    if (theirs.get("draft_offer") or {}).get("state") == "offered" and not mine.get("draft_offer"):
        out["draft_offer"] = theirs["draft_offer"]
    waits = (theirs.get("on_hold") or {}).get("waiting_for")
    if waits and waits != (mine.get("on_hold") or {}).get("waiting_for"):
        said.append(words.merged_hold.format(what=waits))
    if action_work.two_texts(view, kept.id, other.id):
        said.append(words.merged_draft)

    out |= _joined(mine, theirs)
    lines = [mine.get("notes"), words.merged_note.format(text=theirs["text"]), theirs.get("notes")]
    if said:
        lines.append(words.merged_other.format(facts="; ".join(said)))
    if was:
        lines.append(words.merged_was.format(facts="; ".join(was)))
    out["notes"] = "\n".join(line for line in lines if line)
    return out


def outside_fields(view: Any, kept: Any, other: Any, fields: Mapping[str, Any]) -> frozenset[str]:
    """Which of the fields a merge writes hold words from outside, whoever pressed Merge: words taken over from the
    other one that were a stranger's there, and the notes when either side's were, whatever source the kept one
    has. A stranger's words never become the person's by being moved."""

    def outside(record: Any, *names: str) -> bool:
        return from_outside(view, record) or any(
            record.data.get(n) and written_from_outside(view, record, n) for n in names
        )

    found = {n for n in WORDED if n in fields and outside(other, n)}
    if "notes" not in fields:
        return frozenset(found)
    entries = [view.get(kind, other.data[kind]) for kind in ("event", "series") if other.data.get(kind)]
    if (
        outside(other, "text", "notes", "repeat", "on_hold")
        or (kept.data.get("notes") and outside(kept, "notes"))
        or any(e is not None and outside(e, "title") for e in entries)
    ):
        found.add("notes")
    return frozenset(found)


def _day_of_other(mine: Mapping[str, Any], theirs: Mapping[str, Any]) -> bool:
    """Whether the other one's day is the one to keep: the only one, the only certain one, or the earlier."""
    if not mine.get("due"):
        return True
    if bool(mine.get("due_check")) != bool(theirs.get("due_check")):
        return bool(mine.get("due_check")) and str(theirs["due"]) != str(mine["due"])
    return str(theirs["due"]) < str(mine["due"])


def _joined(mine: Mapping[str, Any], theirs: Mapping[str, Any]) -> dict[str, Any]:
    """What both can hold, joined; only what changes."""
    out: dict[str, Any] = {}
    promised = list(dict.fromkeys([*(mine.get("promised_to") or []), *(theirs.get("promised_to") or [])]))
    if promised != list(mine.get("promised_to") or []):
        out["promised_to"] = promised
    if theirs.get("basis") and (not mine.get("basis") or theirs["basis"] == "said" != mine["basis"]):
        out["basis"] = theirs["basis"]
    told = dict(mine.get("told") or {})
    for person, day in (theirs.get("told") or {}).items():
        told[person] = min(str(day), str(told.get(person, day)))
    if told != (mine.get("told") or {}):
        out["told"] = told
    chased = {p: list(days) for p, days in (mine.get("followed_up") or {}).items()}
    for person, days in (theirs.get("followed_up") or {}).items():
        chased[person] = sorted({str(d) for d in [*chased.get(person, []), *days]})
    if chased != (mine.get("followed_up") or {}):
        out["followed_up"] = chased
    if theirs.get("news"):
        out["news"] = sorted([*(mine.get("news") or []), *theirs["news"]], key=lambda n: str(n["on"]))
    if theirs.get("source") and not mine.get("source"):
        out["source"] = theirs["source"]
        if theirs.get("asked_by_mail"):
            out["asked_by_mail"] = True  # what it says is of the message it came from
    quotes = [e for e in (theirs.get("evidence"), *(theirs.get("also_said") or [])) if e]
    if quotes and not mine.get("evidence"):
        out["evidence"] = quotes.pop(0)
    held = [mine.get("evidence"), out.get("evidence"), *(mine.get("also_said") or [])]
    more = [e for e in quotes if e not in held]
    if more:
        out["also_said"] = [*(mine.get("also_said") or []), *more]
    if theirs.get("cant_wait") and not mine.get("cant_wait"):
        out["cant_wait"] = theirs["cant_wait"]
    return out
