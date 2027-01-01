"""People memory (design 6.32): what the records say about one person, worked out by rules, each part with the words or
the record it rests on.

- *Last in touch*: the latest mail from them, the latest mail the person sent them (read from the watched mail), the
  latest message the person copied to send them, or the latest entry they were on that has ended.
- *Open with them*: what they asked of the person (replies owed), what the person asked of them (open questions), and
  the promises both ways, each with the exact words it was made from.
- *How they like to be reached*: the ways kept on their record, and the one they last wrote from.
- *Their dates*: facts about them with a date word (a birthday) and the day it next falls on, and facts about them
  with a full date still ahead.
- *What matters to them*: the facts the person kept about them, newest first.

It also finds the promises that have gone quiet, which become a line on Today. A person's name in a fact is read by the
same rules every other screen uses; nothing here calls AI, and a record the person has not kept (an untrusted or
inferred fact) is never shown as something they said or care about. Reads only."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from engine import action_reads, deferral, entry_rules, person_facts, promises
from engine.blocked import standing_hold
from engine.contacts import all_values, reach_lists
from engine.date_names import DateNames, date_names
from engine.entry_state import stands
from engine.firm_due import firm_due
from engine.meeting_guests import guests, window
from engine.names import entry_parts
from engine.projects import language_for
from engine.question_sent import unsent

_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


@dataclass(frozen=True)
class Item:
    """One thing open with a person. `kind`: promised_to (the person promised it to them), promised_by (they promised
    it to the person), asked_of (a question to them) or asked_by (a reply the person owes them, or a question they put
    to the person, for one whose input said who asked). `record` is the kind of record it is (action or question) and
    `id` its id. `quote` is the exact words it was made from, when the record
    carries them, and `source` the input they came from. `quiet` is the days with no news (since it was made, or its
    latest news or chase); `since` that day."""

    kind: str
    record: str
    id: str
    text: str
    due: date | None = None
    quote: str | None = None
    source: str | None = None
    quiet: int = 0
    since: date | None = None
    #: For a question to them that hasn't gone out: how it stands (`question_sent.unsent`).
    unsent: str | None = None
    #: For a to-do, whether somebody said they would do it (`promises.promised`); else it is only for them, or theirs.
    promised: bool = False


@dataclass(frozen=True)
class Touch:
    """The last contact with a person. `kind`: from (mail from them), to (mail or a copied message to them) or met (an
    entry they were on). `record_kind` and `record` name the record that shows it; `subject` is its title, outside
    text when `untrusted`."""

    kind: str
    on: date
    record_kind: str | None = None
    record: str | None = None
    subject: str | None = None
    untrusted: bool = False


@dataclass(frozen=True)
class Reach:
    """How a person likes to be reached: the ways kept on their record (`kept`, channel to address), and the channel of
    the mail they last wrote from (`replies_on`, a key of `kept`), shown with the input it was read from."""

    kept: dict[str, list[str]] = field(default_factory=dict)
    replies_on: str | None = None
    replies_record: str | None = None


@dataclass(frozen=True)
class Dated:
    """A fact about a person that carries a date. `on` is the next day it falls on, none when no month and day could be
    read; `yearly` says it comes round every year."""

    fact: str
    text: str
    on: date | None
    yearly: bool
    quote: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class Kept:
    """A fact the person kept about someone, with the day it was true as of."""

    fact: str
    text: str
    as_of: date | None = None
    quote: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class Memory:
    """Everything the records say about one person, by part. A part with nothing in it is empty or none."""

    person: str
    name: str
    last_in_touch: Touch | None
    asked_of: list[Item]
    asked_by: list[Item]
    promised_to: list[Item]
    promised_by: list[Item]
    reach: Reach
    dates: list[Dated]
    matters: list[Kept]


@dataclass(frozen=True)
class Quiet:
    """A promise that has gone quiet: the open action, the `person` to follow up with, `direction` (to: the person
    promised it to them; from: they promised it to the person), its words and exact `quote`, its day, the `quiet` days
    with no news and the day they count from."""

    action: str
    person: str
    direction: str
    text: str
    quiet: int
    since: date
    due: date | None = None
    quote: str | None = None
    project: str | None = None
    #: Whether somebody said they would do it (`promises.promised`), so the line may say so.
    promised: bool = False


def local_day(value: Any, here: ZoneInfo) -> date | None:
    """The person's own day for a stored time (a stored time with no zone is UTC); none when it can't be read."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(here).date()


def _made_on(view: Any, kind: str, record_id: str, here: ZoneInfo) -> date | None:
    rows = view.ledger(kind=kind, record_id=record_id)
    return local_day(rows[0]["at"], here) if rows else None


def _heard(data: dict[str, Any]) -> list[date]:
    """The days an action had news, was told or was chased."""
    days = [date.fromisoformat(str(n["on"])) for n in data.get("news") or []]
    days += [date.fromisoformat(str(d)) for d in (data.get("told") or {}).values()]
    days += [date.fromisoformat(str(d)) for given in (data.get("followed_up") or {}).values() for d in given]
    return days


def action_item(view: Any, kind: str, record: Any, today: date, here: ZoneInfo) -> Item:
    d = record.data
    heard = _heard(d)
    since = max(heard, default=None) or _made_on(view, "action", record.id, here) or today
    evidence = d.get("evidence") or {}
    return Item(
        kind,
        "action",
        record.id,
        str(d["text"]),
        date.fromisoformat(str(d["due"])) if d.get("due") else None,
        evidence.get("quote"),
        d.get("source") or evidence.get("source"),
        max(0, (today - since).days),
        since,
        promised=promises.promised(d),
    )


def _order(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda i: (i.due is None, i.due or date.max, i.text.casefold(), i.id))


KINDS = ("promised_to", "promised_by", "asked_of", "asked_by")

#: The open records between the person and each other person: by that person's id, then by kind.
OpenIndex = dict[str, dict[str, list[Any]]]


def open_index(view: Any, pm: str | None) -> OpenIndex:
    """Every open to-do and question between the person and somebody else, by who that is and then by kind
    (promised_to, promised_by, asked_of, asked_by): the records are read once for a whole read, however many meetings
    and people ask what is open with someone. A promise someone else made to a third person is not between them."""

    def read() -> OpenIndex:
        found: OpenIndex = {}

        def add(person: str | None, kind: str, record: Any) -> None:
            if person:
                found.setdefault(person, {k: [] for k in KINDS})[kind].append(record)

        for record in action_reads.open_only(view):
            d = record.data
            if d.get("status") != "open":
                continue
            owners = {o.get("person") for o in d.get("owners") or []}
            promised = dict.fromkeys(d.get("promised_to") or [])
            if d.get("reply_owed"):
                if pm in owners:
                    add(d.get("asker"), "asked_by", record)
            elif pm in owners:
                for person in promised:
                    add(person, "promised_to", record)
            elif pm in promised or (not promised and promises.is_promise(d)):
                # Theirs because they promised it. A to-do the person handed them is open with them, on their page, but
                # they didn't promise it, so it isn't listed as a promise.
                for person in sorted(o for o in owners if o):
                    add(person, "promised_by", record)
        for record in view.shared_list("question"):
            d = record.data
            if d.get("to") == pm and d.get("status") == "open":
                add(d.get("asker"), "asked_by", record)
            if d.get("status") in ("open", "sent"):
                add(d.get("to"), "asked_of", record)
        return found

    return view.derived(("open with each person", pm), read)


def open_with(
    view: Any,
    pm: str | None,
    person: str,
    today: date,
    here: ZoneInfo,
    hide: Callable[[Mapping[str, Any]], bool] | None = None,
    index: OpenIndex | None = None,
) -> dict[str, list[Item]]:
    """What is open between the person and one other, by `kind` (promised_to, promised_by, asked_of, asked_by): earliest
    day first, an item with none last. `hide` is a test for the records a draft must not draw on (those outside the
    area it is about, `areas.outside`); the screens pass none. `index`: the open records by person, when the caller
    asks about several people in one read."""
    held = (index if index is not None else open_index(view, pm)).get(person) or {}
    found: dict[str, list[Item]] = {}
    for kind in KINDS:
        items = []
        for record in held.get(kind, ()):
            d = record.data
            if hide is not None and hide(d):
                continue
            if record.kind == "action":
                items.append(action_item(view, kind, record, today, here))
                continue
            made = _made_on(view, "question", record.id, here)
            items.append(
                Item(kind, "question", record.id, str(d["title"]), None, None, d.get("source"), 0, made, unsent(d, pm))
            )
        found[kind] = _order(items)
    return found


# ---- last in touch ----------------------------------------


def _sources_by_item(view: Any) -> dict[tuple[str, str], str]:
    """The latest input saved from each watched item, by the watched source and the item's key."""
    found: dict[tuple[str, str], str] = {}
    for source_id, _, watched in sorted(
        view.project("source", ("received_at", "watched")), key=lambda r: (str(r[1]), r[0])
    ):
        watched = watched or {}
        if watched.get("source") and watched.get("key"):
            found[(str(watched["source"]), str(watched["key"]))] = source_id
    return found


class _Matcher:
    """Whether a header entry (`Name <address>`) is one person, remembered so each entry is read once."""

    def __init__(self, people: Any):
        self.people = people
        self.known: dict[str, set[str]] = {}

    def of(self, entry: str) -> set[str]:
        if entry not in self.known:
            self.known[entry] = self.people.match_entries([entry])
        return self.known[entry]


def _marks_of(person: Any) -> tuple[str, ...] | None:
    """Text a message that names this person (by an address they can be reached at, or by a full name or alias) must
    hold, in lower case: each address, and the longest plain word of each name. A message that holds none of them can
    name the person by no header entry, so it is never read. None when a name or address can't be reduced to plain
    text this way (the messages are then all read)."""
    if person is None:
        return None
    marks: set[str] = set()
    for value in all_values(person.get("how_to_reach")):
        if "@" in value:
            mark = value.strip().lower()
            if not mark.isascii() or not mark:
                return None
            marks.add(mark)
    for name in [person.get("full_name") or "", *person.get("aliases", [])]:
        if not name:
            continue
        if not name.isascii():
            return None
        words = re.findall(r"[a-z0-9]+", name.lower())
        longest = max(words, key=len, default="")
        if len(longest) < 2:
            return None
        marks.add(longest)
    return tuple(sorted(marks)) if marks else None


def _mail_touches(
    view: Any, people: Any, pm: str | None, person: str, here: ZoneInfo
) -> list[tuple[Touch, str | None]]:
    """The mail the watched mailboxes hold from the person or sent to them by the person, each with the address of the
    sender when it is from them."""
    matcher = _Matcher(people)
    sources = None
    found: list[tuple[Touch, str | None]] = []
    rows = view.project(
        "snapshot",
        ("message", "gone", "deleted", "seen_at", "source", "key", "title"),
        mentioning=_marks_of(getattr(people, "records", {}).get(person)),
    )
    for snap_id, message, gone, deleted, seen_at, source, key, title in rows:
        if not message or gone or deleted:
            continue
        sender = message.get("sender")
        day = local_day(message.get("received") or seen_at, here)
        if day is None or not sender:
            continue
        who = matcher.of(sender)
        kind = None
        if person in who:
            kind = "from"
        elif pm is not None and pm in who and any(person in matcher.of(p) for p in message.get("participants") or []):
            kind = "to"
        if kind is None:
            continue
        if sources is None:
            sources = _sources_by_item(view)
        record = sources.get((str(source), str(key)))
        found.append(
            (
                Touch(kind, day, "source" if record else "snapshot", record or snap_id, title, True),
                sender if kind == "from" else None,
            )
        )
    return found


def last_in_touch(view: Any, cfg: Any, people: Any, person: str, now: datetime) -> tuple[Touch | None, str | None]:
    """The latest contact with a person (mail from them, mail or a copied message to them, an entry they were on that
    has ended), with the address they last wrote from. A later day wins; on one day, mail from them over mail to them
    over an entry."""
    from engine.today import zone

    here = zone(cfg)
    pm = cfg.workspace.user.person
    touches = _mail_touches(view, people, pm, person, here)
    for copy in view.list("copy"):
        day = local_day(copy.data["at"], here) if copy.data.get("person") == person else None
        if day is not None:
            touches.append((Touch("to", day, "copy", copy.id, None), None))
    mine = entry_rules.identity(view, cfg)
    for entry in view.list("event"):
        spans = window(entry.data, here)
        if spans is None or spans[1] > now or not stands(entry.data):
            continue
        if any(g.person == person for g in guests(view, cfg, entry.data, mine=mine)):
            touches.append(
                (
                    Touch(
                        "met",
                        spans[1].astimezone(here).date(),
                        "event",
                        entry.id,
                        entry.data["title"],
                        entry.data.get("trust") == "untrusted",
                    ),
                    None,
                )
            )
    if not touches:
        return None, None
    order = {"from": 0, "to": 1, "met": 2}
    best = max(touches, key=lambda t: (t[0].on, -order[t[0].kind], t[0].record or ""))[0]
    latest = max((t for t in touches if t[0].kind == "from"), key=lambda t: (t[0].on, t[0].record or ""), default=None)
    return best, latest[1] if latest else None


def last_days(view: Any, cfg: Any, people: Any, persons: set[str], now: datetime) -> dict[str, date]:
    """The day each of these people was last in touch, as `last_in_touch` says it, found in one pass over the mail, the
    copies and the entries however many people are asked about. Nobody without a contact is in the answer."""
    from engine.today import zone

    here, pm, matcher = zone(cfg), cfg.workspace.user.person, _Matcher(people)
    found: dict[str, date] = {}

    def saw(who: set[str], day: date | None) -> None:
        for person in who & persons if day is not None else ():
            if person not in found or day > found[person]:
                found[person] = day

    if not persons:
        return found
    for _, message, gone, deleted, seen_at in view.project("snapshot", ("message", "gone", "deleted", "seen_at")):
        if not message or gone or deleted or not message.get("sender"):
            continue
        day = local_day(message.get("received") or seen_at, here)
        wrote = matcher.of(message["sender"])
        saw(wrote, day)
        if pm is not None and pm in wrote:
            for entry in message.get("participants") or []:
                saw(matcher.of(entry), day)
    for copy in view.list("copy"):
        saw({copy.data.get("person")}, local_day(copy.data["at"], here))
    mine = entry_rules.identity(view, cfg)
    for entry in view.list("event"):
        spans = window(entry.data, here)
        if spans is not None and spans[1] <= now and stands(entry.data):
            saw({g.person for g in guests(view, cfg, entry.data, mine=mine)}, spans[1].astimezone(here).date())
    return found


def reach_of(view: Any, person: Any, written_from: str | None, written_record: str | None) -> Reach:
    """The ways kept on a person's record, and the one they last wrote from: the channel whose address is the one the
    latest mail from them came from."""
    kept = reach_lists(person.data.get("how_to_reach"))
    address = entry_parts(written_from)[1].strip().casefold() if written_from else ""
    channel = next((k for k, vs in sorted(kept.items()) if address and address in {v.casefold() for v in vs}), None)
    return Reach(kept, channel, written_record if channel else None)


# ---- dates and what matters ----------------------------------------


def _month_day(text: str, names: DateNames | None) -> tuple[int, int, int | None] | None:
    """A month, a day and perhaps a year written in a text: an ISO date, or a month name and a day the way the
    language writes them (none of the second kind without a language the app has names for)."""
    found = _ISO.search(text)
    if found:
        return int(found.group(2)), int(found.group(3)), int(found.group(1))
    for pattern, month_at, day_at in names.patterns if names else ():
        for match in pattern.finditer(text):
            month = names.months.get(match.group(month_at).casefold()) if names else None
            day = int(match.group(day_at))
            if month and 1 <= day <= 31:
                return month, day, int(match.group(3)) if match.group(3) else None
    return None


def _next_on(month: int, day: int, today: date) -> date | None:
    """The next day on or after `today` that a yearly date falls on. A 29 February falls on the last day of February in
    a year that has none, as a yearly repeat does."""
    for year in range(today.year, today.year + 2):
        try:
            found = date(year, month, day)
        except ValueError:
            if (month, day) != (2, 29):
                return None
            found = date(year, 2, 28)
        if found >= today:
            return found
    return None


def next_on(month: int, day: int, today: date) -> date | None:
    """The next day a yearly date falls on (`_next_on`), for the screens that show when a named date comes round."""
    return _next_on(month, day, today)


def facts_about(
    view: Any,
    people: Any,
    person: str,
    cfg: Any,
    today: date,
    hide: Callable[[Mapping[str, Any]], bool] | None = None,
) -> tuple[list[Dated], list[Kept]]:
    """The facts the person kept that name this person, split into their dates and what matters to them. A fact the
    assistant only inferred, one from outside content, one someone else said and one that a newer fact replaced are
    left out, and so is one `hide` says a draft must not draw on."""
    from engine.today import zone

    rules = cfg.steward.people
    set_words = [w.casefold() for w in rules.date_words if w.strip()]
    from engine.facts import replaced_ids

    facts = view.shared_list("fact")
    replaced = replaced_ids(facts, hide)
    dates: list[Dated] = []
    kept: list[Kept] = []
    here = zone(cfg)
    for fact in facts:
        d = fact.data
        if fact.id in replaced or d.get("trust") == "untrusted" or d.get("basis") not in (None, "person"):
            continue
        if hide is not None and hide(d):
            continue
        if not people.mentions(str(d["text"]), person):
            continue
        evidence = d.get("evidence") or {}
        text = str(d["text"])
        shared = {"quote": evidence.get("quote"), "source": d.get("source") or evidence.get("source")}
        names = date_names(language_for(view, cfg.workspace.language, fact))
        words = set_words + list(names.yearly_words if names else ())
        parsed = _month_day(text, names)
        if parsed is not None and any(w in text.casefold() for w in words):
            dates.append(Dated(fact.id, text, _next_on(parsed[0], parsed[1], today), True, **shared))
        elif any(w in text.casefold() for w in words):
            dates.append(Dated(fact.id, text, None, True, **shared))
        elif parsed is not None and parsed[2] is not None:
            try:
                once = date(parsed[2], parsed[0], parsed[1])
            except ValueError:
                once = None
            if once is not None and once >= today:
                dates.append(Dated(fact.id, text, once, False, **shared))
                continue
            kept.append(Kept(fact.id, text, _as_of(d, view, fact.id, here), **shared))
        else:
            kept.append(Kept(fact.id, text, _as_of(d, view, fact.id, here), **shared))
    dates.sort(key=lambda x: (x.on is None, x.on or date.max, x.text.casefold(), x.fact))
    kept.sort(key=lambda x: (x.as_of or date.min, x.fact), reverse=True)
    return dates[: rules.max_facts], kept[: rules.max_facts]


def _as_of(data: dict[str, Any], view: Any, fact_id: str, here: ZoneInfo) -> date | None:
    if data.get("as_of"):
        return date.fromisoformat(str(data["as_of"]))
    return _made_on(view, "fact", fact_id, here)


# ---- the whole page ----------------------------------------


def named_dates(view: Any, cfg: Any, data: Mapping[str, Any], today: date) -> list[Dated]:
    """The named dates the person saved for someone on their personal side, each with the next day it falls on. They
    are read through the personal side's door (`person_facts.on_side`), so no other side's work ever sees them."""
    from engine import person_facts, sides

    personal = sides.personal_project(view, cfg)
    if personal is None:
        return []
    out = []
    for i, d in enumerate(person_facts.on_side(data, personal).get("dates") or []):
        out.append(Dated(f"date:{personal}:{i}", str(d["name"]), _next_on(int(d["month"]), int(d["day"]), today), True))
    return out


def memory(
    store: Any, cfg: Any, person_id: str, now: datetime, hide: Callable[[Mapping[str, Any]], bool] | None = None
) -> Memory | None:
    """What the records say about one person, or None when there is no such person. A draft built from it passes `hide`
    (the records outside the area it is about), so what it reads stops at that area; the page passes none."""
    from engine.names import People
    from engine.today import zone

    view = store.read()
    record = view.get("person", person_id, include_deleted=True)
    if record is None:
        return None
    people = People(store, cfg)
    here = zone(cfg)
    today = now.astimezone(here).date()
    items = open_with(view, cfg.workspace.user.person, person_id, today, here, hide)
    touch, written_from = last_in_touch(view, cfg, people, person_id, now)
    record_for_touch = touch.record if touch is not None and touch.kind == "from" else None
    dates, matters = facts_about(view, people, person_id, cfg, today, hide)
    if hide is None:  # the person's own page: their named dates from the personal side too; a draft never reads them
        dates = sorted(
            [*named_dates(view, cfg, record.data, today), *dates],
            key=lambda x: (x.on is None, x.on or date.max, x.text.casefold(), x.fact),
        )
    return Memory(
        person_id,
        str(record.data["full_name"]),
        touch,
        items["asked_of"],
        items["asked_by"],
        items["promised_to"],
        items["promised_by"],
        reach_of(view, record, written_from, record_for_touch),
        dates,
        matters,
    )


# ---- promises gone quiet ----------------------------------------


def quiet_promises(
    store: Any,
    cfg: Any,
    today: date,
    *,
    skip: set[str] | frozenset[str] = frozenset(),
) -> list[Quiet]:
    """The open promises to or from someone that have had no news for `steward.people.quiet_promise_days`, longest quiet
    first. The days count from when it was made or from its latest news, chase or notice. Left out: an action in `skip`
    (it already has a line), one on hold or with an ending waiting for the person's Keep, a reply owed (it has its own
    line), one of the person's own past its day (the overdue line has it), a promise someone made to a third person,
    and a promise from someone the person reports to or only watches, who is waited on and never chased. Nothing is
    shown when the setting is zero."""
    from engine.names import People
    from engine.scope import stance_of
    from engine.today import zone

    wait = cfg.steward.people.quiet_promise_days
    pm = cfg.workspace.user.person
    if wait <= 0 or pm is None:
        return []
    view = store.read()
    here = zone(cfg)
    people = People(store, cfg)
    pending = promises.pending_endings(view)
    off_the_chase = deferral.put_off(view, today)
    found: list[Quiet] = []
    for record in action_reads.open_only(view):
        d = record.data
        if d.get("status") != "open" or d.get("reply_owed") or record.id in skip or record.id in pending:
            continue
        if record.id in off_the_chase:
            continue
        if not promises.is_promise(d) or standing_hold(view, d, people, here, pm, today=today):
            continue
        owners = [o["person"] for o in d.get("owners") or [] if o.get("person")]
        promised = [p for p in d.get("promised_to") or [] if p != pm]
        if pm in owners:
            due = firm_due(d)
            if not promised or (due is not None and due < today):
                continue  # a promise past its day is on the overdue line already
            who, direction = promised[0], "to"
        else:
            if not owners or (d.get("promised_to") and pm not in d["promised_to"]):
                continue
            who, direction = owners[0], "from"
            if stance_of(view, cfg.steward, who, person_facts.side_of(view, d)) in ("report_to", "watch"):
                continue
        recent = max(_heard(d), default=None)
        if recent is not None and (today - recent).days < wait:
            continue
        since = max(recent or date.min, _made_on(view, "action", record.id, here) or date.min)
        if since == date.min:
            continue
        quiet = (today - since).days
        if quiet < wait:
            continue
        due = date.fromisoformat(str(d["due"])) if d.get("due") else None
        evidence = d.get("evidence") or {}
        found.append(
            Quiet(
                record.id,
                who,
                direction,
                str(d["text"]),
                quiet,
                since,
                due,
                evidence.get("quote"),
                d.get("project"),
                promises.promised(d),
            )
        )
    return sorted(found, key=lambda q: (-q.quiet, q.action))
