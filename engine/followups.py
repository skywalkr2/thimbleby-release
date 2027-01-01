"""Follow-ups by person (design 7.5): what each person has from the PM, and one clean message to copy.

The PM comes first (decisions and the PM's own actions), then everyone else A to Z. A copied message has a greeting,
the questions (numbered when there are several), the person's action items with project and due date, and a closing
line; its wording comes from config/language.yaml.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, tzinfo
from typing import Any

from engine import (
    act_sides,
    action_reads,
    answer_pointed,
    audience,
    days_off,
    ended_questions,
    greetings,
    learn,
    outward,
    person_facts,
    promises,
    secrets_kept,
    sent_version,
    sides,
    to_you,
)
from engine.blocked import ViewNames, blocker_of, blocker_problem
from engine.cleaning import normalize
from engine.config import Config
from engine.contacts import all_values
from engine.dispatcher import signal
from engine.entry_state import stands
from engine.firm_due import firm_due
from engine.local_day import day_text
from engine.names import People
from engine.owed import PAUSED, PUT_OFF, Owed, Owing
from engine.scope import stance_of
from engine.storage import Store, WriteContext
from engine.today import local_day, zone
from engine.views import views_of_item
from engine.written_dates import day_words, plain_dates

_PM = WriteContext(actor="pm", trust="trusted", op="followup")

#: Questions that hold an item until the PM says who: answered on the item itself.
ROUTING = ("held-op", "owner")

#: Questions the app asks about its own connections (a source that can't be read): a decision about the app, never a
#: follow-up, so Follow-ups leaves them out. Today shows them as the line for the stopped source.
ABOUT_THE_APP = ("watch",)


@dataclass
class LeftOut:
    """Something that went in the same first message as what a nudge lists and was answered (a question) or done (an
    action) since, so the nudge leaves it out: its `kind`, `id` and `text`, and `on`, the day it was settled."""

    kind: str
    id: str
    text: str
    on: str


@dataclass
class Nudge:
    """A follow-up message to one person about what has gone unanswered as long as the follow-up rule says: its `text`,
    which follow-up it is (`round`: 1, or 2 and up once chased before), the ids of what it lists and what it leaves
    out because it was settled since."""

    text: str
    round: int
    question_ids: list[str]
    action_ids: list[str]
    left_out: list[LeftOut] = field(default_factory=list)
    #: Whether a password, a code or an account number in what it lists was left out of the message.
    secret_left_out: bool = False


#: Stances (design 6.34) whose people are never told their actions in a drafted message.
UNTOLD_STANCES = frozenset({"watch", "report_to"})


@dataclass
class Section:
    person: str
    name: str
    is_pm: bool
    #: The side this section is for (the id of its top project), when it was made per side (`sections_by_side`): every
    #: row in it is on that side, or on none. None for a section across sides, and for the person's own.
    side: str | None = None
    #: The side's name and the person's organization, for the line that says who and on which side.
    side_name: str | None = None
    org_name: str | None = None
    questions: list[dict[str, Any]] = field(default_factory=list)
    #: Open questions held for a meeting or a day, out of To send until it comes (`held_until` on each).
    later: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    #: Sent questions and told to-dos the person put off until a later day (`engine.deferral`): out of Waiting, with
    #: their sent date and first wait kept, until that day (`held_until`). Unsent questions held for a day are in
    #: `later`.
    later_actions: list[dict[str, Any]] = field(default_factory=list)
    #: What the message leaves out because its source limits who may see it and this person is outside that group:
    #: each `kind`, `id`, `text` and `limited_to` (the names it is limited to). The person sees it; the message doesn't.
    limited: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    #: The same for the message (`Nudge.secret_left_out`).
    secret_left_out: bool = False
    to_send: int = 0
    #: The day the oldest of what is to send became ready to send, where the workspace is; none when nothing is.
    ready_since: str | None = None
    #: The day the person is next at work when they are away or on a holiday today; none when they work today.
    out_until: str | None = None
    #: The first day of an absence with no return date that covers today; then `out_until` is none, never a made-up day.
    out_since: str | None = None
    nudge: Nudge | None = None
    #: The sides other than their own that the open questions in the message use information from, and whether one that
    #: could not be told is among them, while the person has not allowed them; and the approval card's words for it. The
    #: message is not offered to copy, and the questions are not marked sent, until they are allowed.
    uses_sides: list[str] = field(default_factory=list)
    uses_unknown: bool = False
    sides_problem: str | None = None
    #: The same for the questions a follow-up lists (asked before): the sides they use that are not allowed as they
    #: stand now, and the approval card's words for them. A follow-up is checked as the first message was, so a question
    #: whose words, recipient or sides changed since it was allowed needs the person's tick again.
    nudge_uses_sides: list[str] = field(default_factory=list)
    nudge_uses_unknown: bool = False
    nudge_sides_problem: str | None = None


def actions_to_send(store: Store, cfg: Config, today: date | None = None) -> set[str]:
    """The ids of the open actions that are "to send" (design 6.10) as of `today` (the person's own day by default):
    `engine.owed` says so for an owner who is not the person and not someone they only watch or report to. The same
    state the Follow-ups groups show, for a row to carry as a marker."""
    view = store.read()
    people = People(store, cfg)
    here = zone(cfg)
    today = today or local_day(datetime.now(UTC), here)
    # An ending waits only on what is out with someone, so what is to send never reads the changes.
    owing = Owing(view, cfg, people.pm, today, people=people, here=here, pending=set())
    found = set()
    for a in action_reads.open_only(view):
        d = a.data
        for owner in d.get("owners", []):
            who = owner["person"]
            if who == people.pm or stance_of(view, cfg.steward, who, person_facts.side_of(view, d)) in UNTOLD_STANCES:
                continue
            limit = audience.limit_of_record(view, d)
            if limit is not None and not audience.within(limit, people, who, ""):
                continue  # no message to them carries it, so it isn't to send
            if owing.action(a, who).to_send:
                found.add(a.id)
    return found


def next_step(
    cfg: Config, owed: Owed, *, waits_for: str | None = None, back_on: date | None = None, back_open: bool = False
) -> str:
    """What the person does next about one row, in words from the wording sheet, from its one state (`engine.owed`) and
    never a judgment of its own: send it; wait for what it is on hold for (`waits_for`); wait until the person is back
    (`back_on`, or `back_open` with no day given); answer the ending that waits; follow up now; or follow up on the
    first day the rule says yes."""
    shown = lambda day: day_words(day, cfg.language.messages.date_format)  # noqa: E731
    word = lambda key: sides.word(cfg, f"followups.next.{key}")  # noqa: E731
    if owed.state == PUT_OFF and owed.day is not None:
        return word("deferred" if owed.out else "later").format(date=shown(owed.day))
    if owed.to_send:
        return word("send")
    if owed.state == PAUSED:
        return word("hold").format(what=waits_for or "")
    if owed.why == "ending":
        return word("ending")
    if back_open:
        return word("back_open")
    if back_on is not None:
        return word("back").format(date=shown(back_on))
    if owed.chase_due:
        return word("chase_now")
    return word("chase_on").format(date=shown(owed.next)) if owed.next is not None else word("wait")


def next_touch(cfg: Config, today: date, owed: Owed, due: date | None = None) -> tuple[str | None, str | None]:
    """The next time to follow up on something already sent, and what that rests on, from its one state
    (`engine.owed`); nothing is decided here that it did not decide. The day (an ISO date) is the first day the rule
    says yes, or today when it already does. The evidence is a sentence from the wording sheet naming the dates and days
    the rule used, and "no word since" is always the latest word either way. None for both when nothing was sent or
    heard, or nothing dates it."""
    if owed.last_word is None or owed.next is None or owed.state in (PAUSED, PUT_OFF) or owed.why == "away":
        return None, None
    rule = cfg.ui.followups
    shown = lambda day: day_words(day, cfg.language.messages.date_format)  # noqa: E731
    day = today if owed.chase_due else owed.next
    values = {"since": shown(owed.last_word), "next": shown(day), "count": owed.replies}
    if owed.why == "question":
        values["days"] = rule.question_after_days
    elif owed.why == "undated":
        values["days"] = rule.undated_after_days
    elif owed.why == "dated" and due is not None:
        values |= {"due": shown(due), "window": rule.action_due_within_days, "days": rule.question_after_days}
    return day.isoformat(), sides.word(cfg, f"followups.why.{owed.why}").format(**values)


def _said_day(view: Any, data: dict[str, Any], here: tzinfo) -> str | None:
    """The day a promise was said or received, from the source its words came from: that input's own time. None when
    the record names no source (the person's own note is not a message they received) or the source has no time."""
    source = (data.get("evidence") or {}).get("source") or data.get("source")
    found = view.get("source", source) if source and source != "note" else None
    if found is None:
        return None
    stamp = found.data.get("sent_at") or found.data.get("received_at")
    return _day(str(stamp), here) if stamp else None


def sections(store: Store, cfg: Config, today: date) -> list[Section]:
    """Each person's questions and actions with what is due a follow-up, across sides (`_sections`)."""
    return _sections(store, cfg, today, split=False)


def sections_by_side(store: Store, cfg: Config, today: date) -> list[Section]:
    """The same, one section per person per side (design 7.5): a person who has something on two sides has two
    sections, each with its own message, follow-up, counts and ages made from that side's rows only, so a message never
    joins what belongs to two sides. A row on no side sits in the person's section for no side. The person's own
    section stays one."""
    return _sections(store, cfg, today, split=True)


def _sections(store: Store, cfg: Config, today: date, *, split: bool) -> list[Section]:
    """Each person's questions and actions, each with its one state (`engine.owed`): what is to send, what is due a
    follow-up, and what is paused, put off or answered. Today's lines, the message and the promise rule read the same
    state, so they cover the same things. Each row carries its `side`, from its project."""
    people = People(store, cfg)
    reader = store.read()
    here = zone(cfg)
    made_actions = reader.creators("action")

    def made_on(action_id: str) -> date | None:
        return date.fromisoformat(_day(made_actions[action_id][1], here)) if action_id in made_actions else None

    owing = Owing(reader, cfg, people.pm, today, people=people, here=here, made=made_on)
    put_off, held_up, back_on = owing.put_off, owing.held_up, owing.back_on
    read_once: dict[str, Any] = {}

    def replies() -> dict[str, dict[str, Any]]:
        """The replies the assistant read, looked up the first time a sent question needs them and no sooner."""
        if "replies" not in read_once:
            read_once["replies"] = _replies_to_questions(reader, here)
        return read_once["replies"]

    projects = sides.project_names(reader, cfg)
    project_links = {p.id: p.data.get("links", []) for p in store.read().list("project")}
    project_parents = {p.id: projects.get(p.data.get("parent") or "") for p in store.read().list("project")}
    by_person: dict[tuple[str, str | None], Section] = {}
    made = reader.creators("question")
    outward = secrets_kept.door(store, cfg)

    def typed_words(question: str) -> tuple[str, ...]:
        """Which of a question's words the person wrote last themselves: those go to its reader as they stand."""
        if "written" not in read_once:
            read_once["written"] = reader.last_writers("question", ("title", "text"))
        return tuple(f for f in ("title", "text") if read_once["written"].get((question, f)) == "pm")

    def their_words(action: str, text: str) -> str:
        """A to-do's words as its owner reads them in a message from the person."""
        return to_you.item_words(reader, cfg, action, text)

    # The sent message each item's latest copy was matched to, for the row's link to it.
    def sent_link(item: str) -> str | None:
        """The sent message an item's latest copy was matched to, whatever the item's own state (a copy the person sent
        from their own mail leaves it unsent). Only the split list, which the Follow-ups screen shows, carries it, so
        the copies are read for that list alone and once."""
        if not split:
            return None
        if "links" not in read_once:
            links: dict[str, str] = {}
            for copy in sorted(reader.list("copy"), key=lambda c: str(c.data["at"])):
                if copy.data.get("kind") == "follow_up" and copy.data.get("sent_source"):
                    for found in (*copy.data.get("questions", []), *copy.data.get("actions", [])):
                        links[found] = copy.data["sent_source"]
            read_once["links"] = links
        return read_once["links"].get(item)

    def open_absence(pid: str) -> bool:
        """Whether a person who is off today is away with no return date: no day to say they are back."""
        return days_off.open_since(reader, pid, today) is not None

    def out_of_reach(
        kind: str, record_id: str, text: str, data: dict[str, Any], person: str, side: str | None = None
    ) -> bool:
        """Whether the record rests on a source whose audience leaves this person out; it is then noted on the
        section, to be left out of every message to them (design 6.35)."""
        limit = audience.limit_of_record(reader, data)
        if limit is None or audience.within(limit, people, person, ""):
            return False
        section(person, side).limited.append(
            {"kind": kind, "id": record_id, "text": text, "limited_to": audience.names_of(people, limit)}
        )
        return True

    side_titles = sides.side_names(reader, cfg)

    def org_name(org_id: str) -> str | None:
        """An organization's name, for the split list's lines only (Today's unsplit list never shows it); the
        organizations are read the first time a person belongs to one."""
        if not split:
            return None
        if "orgs" not in read_once:
            read_once["orgs"] = {o.id: str(o.data.get("name") or "") for o in reader.list("organization")}
        return read_once["orgs"].get(org_id) or None

    def section(pid: str, side: str | None = None) -> Section:
        """The person's section (for a side when split; the person's own is never split)."""
        key = (pid, side if split and pid != people.pm else None)
        if key not in by_person:
            found = reader.get("person", pid)
            org_id = person_facts.value(found.data, "org", key[1]) if found is not None else None
            org = org_name(org_id) if org_id else None
            by_person[key] = Section(
                pid,
                people.name(pid),
                pid == people.pm,
                side=key[1],
                side_name=side_titles.get(key[1]) if key[1] else None,
                org_name=org,
            )
        return by_person[key]

    pointed = answer_pointed.shown(
        store, cfg, [q.id for q in store.read().list("question") if q.data["status"] in ("open", "sent")]
    )
    for q in store.read().list("question"):
        d = q.data
        if d["status"] not in ("open", "sent"):
            continue
        if (d.get("resolves") or {}).get("kind") in ROUTING:
            continue  # answered where the item waits (What changed), so it isn't shown twice
        if (d.get("resolves") or {}).get("kind") in ABOUT_THE_APP:
            continue  # about a stopped connection: it is a line on Today, not a follow-up
        row_side = sides.side_of_item(reader, cfg, q)
        if out_of_reach("question", q.id, d["title"], d, d["to"], row_side):
            continue
        row_views = views_of_item(reader, q)
        sent = local_day(datetime.fromisoformat(d["sent_at"]), here) if d.get("sent_at") else None
        chased = sorted(str(day) for day in d.get("followed_up") or [])
        # The wait counts from the last word to the person: the message, or the latest chase after it.
        last_word = date.fromisoformat(chased[-1]) if chased else sent
        reply = replies().get(q.id) if d["status"] == "sent" else None
        waiting = max(0, (today - last_word).days) if last_word else None
        held_until, held_name = held_until_day(store.read(), d.get("held_for"), today, here)
        owed = owing.question(q, held_until=held_until, heard=date.fromisoformat(reply["on"]) if reply else None)
        later = owed.state == PUT_OFF
        deferred = put_off.get(q.id) if later and owed.out else None
        if deferred is not None:
            held_until, held_name = deferred[0], None
        # An open question is ready to send from the day it was made, or from the day its hold ended if that is later.
        ready = _day(made[q.id][1], here) if q.id in made else None
        if ready and held_until is not None and held_until.isoformat() > ready:
            ready = held_until.isoformat()
        touch = next_touch(cfg, today, owed) if owed.out else (None, None)
        (section(d["to"], row_side).later if later else section(d["to"], row_side).questions).append(
            {
                "held_until": held_until.isoformat() if later and held_until else None,
                "held_for_name": held_name if later else None,
                "ready_since": ready,
                "id": q.id,
                "version": q.version,
                "side": row_side,
                "views": row_views,
                "title": d["title"],
                "text": d.get("text", ""),
                "typed": typed_words(q.id),
                "secret_left_out": bool(d.get("secret_left_out")),
                "links": d.get("links", []),
                "kind": d["kind"],
                "status": d["status"],
                "project_name": ", ".join(projects[p] for p in d.get("projects", []) if p in projects),
                "side_name": ", ".join(
                    n for p in d.get("projects", []) if (n := sides.side_name_of(reader, cfg, p)) is not None
                )
                or None,
                "sent": sent.isoformat() if sent else None,
                "followed_up": chased[-1] if chased else None,
                "chases": len(chased),
                "waiting_days": waiting,
                "waiting_since": sent.isoformat() if sent else None,
                "waiting_since_days": max(0, (today - sent).days) if sent else None,
                "last_contact": last_word.isoformat() if last_word else None,
                "last_contact_days": waiting,
                "next_step": next_step(
                    cfg,
                    owed,
                    back_on=back_on(d["to"]) if owed.out else None,
                    back_open=owed.out and open_absence(d["to"]),
                ),
                "next_touch": touch[0],
                "next_touch_why": touch[1],
                "deferral_signal": deferred[1] if deferred else None,
                "still_waiting": _still_waiting_question(reply, last_word),
                "chase_due": owed.chase_due,
                "holds_up": len(held_up.get(q.id, [])),
                "holds_up_ids": list(held_up.get(q.id, [])),
                "pointed": pointed.get(q.id),
                "sent_source": sent_link(q.id),
                "holds_overdue": owing.pulled.get(q.id, 0),
                "options": d.get("options", []),
                "resolves": d.get("resolves"),
                "uses_sides": _missing_sides(reader, cfg, d),
                "uses_unknown": _missing_unknown(reader, cfg, d),
            }
        )
    open_actions = action_reads.open_only(store.read())
    view = store.read()
    history = owing.history
    soon_days = cfg.ui.followups.soon_days
    owner_changes = view.field_changes("action", ("owners",))
    for a in open_actions:
        d = a.data
        row_side = sides.side_of_item(view, cfg, a)
        row_side_top = person_facts.side_of(view, d)
        row_views = views_of_item(view, a)
        for owner in d.get("owners", []):
            if (
                owner["person"] != people.pm
                and stance_of(view, cfg.steward, owner["person"], row_side_top) in UNTOLD_STANCES
            ):
                continue  # nothing is drafted to someone the person only watches or reports to (design 6.34)
            if out_of_reach("action", a.id, d["text"], d, owner["person"], row_side):
                continue
            owed = owing.action(a, owner["person"])
            told_on = owing.told(a, owner["person"])  # none when what they were told is out of date
            told = told_on.isoformat() if told_on else None
            chases = (d.get("followed_up") or {}).get(owner["person"]) or []
            last_chase = str(max(chases)) if chases else None
            told_days = max(0, (today - told_on).days) if told_on else None
            hold = owing.hold(d)
            blocker = blocker_of(view, d.get("on_hold"), people, here)
            if hold is None and blocker is not None and not blocker.resolved:
                blocker = None  # the hold is over, whatever it waited on: it is due by its own dates again
            first_told = _first_told(history.get(a.id, []), owner["person"], told)
            put = put_off[a.id] if owed.state == PUT_OFF else None
            contact = max([told, *(str(c) for c in chases)]) if told else None
            touch = next_touch(cfg, today, owed, firm_due(d)) if owed.out else (None, None)
            target = section(owner["person"], row_side)
            (target.later_actions if put is not None else target.actions).append(
                {
                    "held_until": put[0].isoformat() if put is not None else None,
                    "deferral_signal": put[1] if put is not None else None,
                    "next_touch": touch[0],
                    "next_touch_why": touch[1],
                    "still_waiting": _still_waiting_action(d, contact) if owed.out else None,
                    "id": a.id,
                    "version": a.version,
                    "owners": [{"person": o["person"], "team": o.get("team")} for o in d.get("owners") or []],
                    "side": row_side,
                    "views": row_views,
                    "text": d["text"],
                    "to_them": their_words(a.id, d["text"]),
                    "secret_left_out": bool(d.get("secret_left_out")),
                    "due": d.get("due"),
                    "due_check": bool(d.get("due") and d.get("due_check")),
                    "project": d.get("project"),
                    "project_name": projects.get(d.get("project"), ""),
                    "parent_name": project_parents.get(d.get("project")),
                    "side_name": sides.side_name_of(view, cfg, d.get("project")),
                    "notes": d.get("notes") or None,
                    "links": project_links.get(d.get("project"), []),
                    "told": told,
                    # Never told, not a promise the owner made themselves (they know it) and not paused.
                    "to_send": owed.to_send,
                    "out": owed.out,
                    "ready_since": None
                    if not owed.to_send
                    else _ready_day(
                        history.get(a.id, []),
                        owner_changes.get(a.id, []),
                        made_actions.get(a.id),
                        owner["person"],
                        owed.why == "changed",
                        here,
                    ),
                    "first_told": first_told,
                    "waiting_since": first_told,
                    "waiting_since_days": max(0, (today - date.fromisoformat(first_told)).days) if first_told else None,
                    "last_contact": told,
                    "last_contact_days": told_days,
                    "said_on": _said_day(view, d, here) if promises.is_promise(d) else None,
                    "next_step": next_step(
                        cfg,
                        owed,
                        waits_for=hold["waiting_for"] if hold else None,
                        back_on=back_on(owner["person"]) if owed.out else None,
                        back_open=owed.out and open_absence(owner["person"]),
                    ),
                    "holds_up_ids": list(held_up.get(a.id, [])),
                    "sent_source": sent_link(a.id) or (d.get("source") if d.get("asked_by_mail") else None),
                    "told_days": told_days,
                    "followed_up": last_chase,
                    "chases": len(chases),
                    "on_hold": hold["waiting_for"] if hold else None,
                    "blocker": asdict(blocker) if blocker is not None else None,
                    "chase_due": owed.chase_due,
                    "due_soon": soon_days > 0
                    and not hold
                    and (deadline := firm_due(d)) is not None
                    and (deadline - today).days <= soon_days,
                    "holds_up": len(held_up.get(a.id, [])),
                    "holds_overdue": owing.pulled.get(a.id, 0),
                }
            )
    for s in by_person.values():
        since = days_off.open_since(reader, s.person, today)
        until = back_on(s.person)
        s.out_since = since.isoformat() if since is not None else None
        s.out_until = until.isoformat() if until is not None and since is None else None
        s.actions.sort(key=lambda a: (("9999" if a["due_check"] else a["due"]) or "9999", a["text"]))
        s.later_actions.sort(key=lambda a: (a["held_until"] or "9999", a["text"]))
        if not s.is_pm:
            s.to_send = sum(q["status"] == "open" for q in s.questions) + sum(a["to_send"] for a in s.actions)
            days = [q["ready_since"] for q in s.questions if q["status"] == "open"] + [
                a["ready_since"] for a in s.actions if a["to_send"]
            ]
            s.ready_since = min((x for x in days if x), default=None)
            s.message = compose(s, cfg, people, outward)
            s.nudge = compose_nudge(s, cfg, people, today, outward)
            _note_sides(reader, cfg, s)
    settled: list[dict[str, str]] | None = None
    messages: list[dict[str, Any]] | None = None
    for s in by_person.values():
        if s.nudge is not None:
            settled = _settled_since_sent(store, here) if settled is None else settled
            messages = [c.data for c in reader.list("copy")] if messages is None else messages
            on_side = (lambda r: sides.side_of_item(reader, cfg, r)) if split else None
            s.nudge.left_out = _left_out(s, settled, on_side, messages)
    return sorted(by_person.values(), key=lambda s: (not s.is_pm, s.name.lower(), s.side_name or ""))


def _replies_to_questions(view: Any, here: tzinfo) -> dict[str, dict[str, Any]]:
    """For each question a reply was handed in about and the assistant has finished reading (the request is done and not
    dismissed), the latest such reply: the request, its source and the day it was received. A question still sent after
    that is one the reply did not settle."""
    found: dict[str, dict[str, Any]] = {}
    for r in sorted(view.marked("request", "answers"), key=lambda x: int(x.id.rpartition("-")[2])):
        d = r.data
        qid = d.get("answers")
        if not qid or d.get("state") != "done" or d.get("dismissed") or not d.get("source"):
            continue
        source = view.get("source", d["source"])
        if source is None:
            continue
        found[qid] = {
            "source": source.id,
            "source_title": source.data.get("title"),
            "on": _day(str(source.data["received_at"]), here),
        }
    return found


def _still_waiting_question(reply: dict[str, Any] | None, last_word: date | None) -> dict[str, Any] | None:
    """A reply the assistant read that left the question open, when it came after the last word to the person: its day,
    source and title. The words are quoted from the source by the route that has the workspace."""
    if reply is None or (last_word is not None and reply["on"] < last_word.isoformat()):
        return None
    return {
        "on": reply["on"],
        "source": reply["source"],
        "source_title": reply["source_title"],
        "text": None,
        "quote": None,
    }


def _still_waiting_action(data: dict[str, Any], contact: str | None) -> dict[str, Any] | None:
    """The latest news on an action when it is a reply that didn't answer and came after the last word to the person:
    its day, what was heard, the exact words and the source."""
    news = sorted(data.get("news") or [], key=lambda n: str(n["on"]))
    if not news or not news[-1].get("non_answer") or (contact is not None and str(news[-1]["on"]) < contact):
        return None
    last = news[-1]
    return {
        "on": str(last["on"]),
        "source": last.get("source"),
        "source_title": None,
        "text": last["text"],
        "quote": last.get("quote"),
    }


def _missing_sides(view: Any, cfg: Config, data: dict[str, Any]) -> list[str]:
    """The added sides of a question that the person has not allowed (as it stands now)."""
    if act_sides.question_problem(view, cfg, data) is None:
        return []
    given = data.get("sides_allowed")
    covered = (
        given
        if given and given.get("covers") == act_sides.base_of({"question": act_sides.question_base(data)})
        else None
    )
    return [s for s in data.get("added_sides") or [] if covered is None or s not in covered["sides"]]


def _missing_unknown(view: Any, cfg: Config, data: dict[str, Any]) -> bool:
    if act_sides.question_problem(view, cfg, data) is None:
        return False
    given = data.get("sides_allowed")
    covered = (
        given
        if given and given.get("covers") == act_sides.base_of({"question": act_sides.question_base(data)})
        else None
    )
    return bool(data.get("sides_unknown")) and (covered is None or not covered.get("unknown"))


def message_questions(s: Section, *, follow_up: bool) -> list[dict[str, Any]]:
    """The questions one of a section's two messages holds: those its follow-up lists, or the open ones its first
    message asks. The one answer to what a tick, a copy or a check covers."""
    if follow_up:
        listed = set(s.nudge.question_ids) if s.nudge is not None else set()
        return [q for q in s.questions if q["id"] in listed]
    return [q for q in s.questions if q["status"] == "open"]


def _note_sides(view: Any, cfg: Config, s: Section) -> None:
    """Name, for one person's message, every side its open questions use information from that isn't allowed yet."""
    open_questions = message_questions(s, follow_up=False)
    missing = list(dict.fromkeys(side for q in open_questions for side in q["uses_sides"]))
    unknown = any(q["uses_unknown"] for q in open_questions)
    if missing or unknown:
        s.uses_sides, s.uses_unknown = missing, unknown
        s.sides_problem = act_sides.sides_text(view, cfg, missing, unknown)
    if s.nudge is not None:
        chased = message_questions(s, follow_up=True)
        missing = list(dict.fromkeys(side for q in chased for side in q["uses_sides"]))
        unknown = any(q["uses_unknown"] for q in chased)
        if missing or unknown:
            s.nudge_uses_sides, s.nudge_uses_unknown = missing, unknown
            s.nudge_sides_problem = act_sides.sides_text(view, cfg, missing, unknown)


def section_of(
    store: Store, cfg: Config, today: date, person: str, *, by_side: bool = False, side: str | None = None
) -> Section | None:
    """One person's section: across sides, or with `by_side` the one for `side` (none for a row on no side), as the
    Follow-ups screen shows it. The one lookup the send, chase and allow steps all use."""
    found = sections_by_side(store, cfg, today) if by_side else sections(store, cfg, today)
    return next((s for s in found if s.person == person and (not by_side or s.side == side)), None)


def sides_block(store: Store, cfg: Config, person: str, today: date) -> str | None:
    """The reason a message to this person can't be copied or have its questions marked sent: the approval card's words
    naming the sides still to allow. None when nothing needs the person's allowance."""
    found = next((s for s in sections(store, cfg, today) if s.person == person), None)
    return found.sides_problem if found is not None else None


def waiting_on(store: Store, cfg: Config, today: date) -> dict[str, tuple[int, int | None]]:
    """For each person something is waiting on, how many things are and how many days the longest has waited: the
    questions sent to them with no answer and the to-dos they were told about, the same two groups the follow-ups
    screen calls waiting on them. The person's own to-dos and anyone with nothing waiting are left out."""
    found: dict[str, tuple[int, int | None]] = {}
    for s in sections(store, cfg, today):
        if s.is_pm:
            continue
        waits = [q["waiting_days"] for q in s.questions if q["status"] == "sent"]
        waits += [a["told_days"] for a in s.actions if a["out"]]
        if waits:
            known = [w for w in waits if w is not None]
            found[s.person] = (len(waits), max(known) if known else None)
    return found


def _day(stamp: str, here: tzinfo) -> str:
    """The day a stored time falls on where the workspace is, as an ISO date (a bare day stays as it is)."""
    return day_text(stamp, here)


def _ready_day(
    history: list[dict[str, Any]],
    owner_history: list[dict[str, Any]],
    created: tuple[str, str] | None,
    person: str,
    reset: bool,
    here: tzinfo,
) -> str | None:
    """The day an action became ready to send to `person` where the workspace is, from the ledger: the day it was
    made, or the day they were made an owner of it if that is later; after something they were told changed, the day of
    that change (the latest change to its words or its date). None when the ledger has no entry for it."""
    days = [_day(created[1], here)] if created else []
    for row in owner_history:
        before = {o.get("person") for o in row["before"] or []}
        if person in {o.get("person") for o in row["after"] or []} and person not in before:
            days.append(_day(row["at"], here))
    if reset:
        days.append(max((_day(row["at"], here) for row in history if row["field"] in ("text", "due")), default=""))
    return max((x for x in days if x), default=None)


def _first_told(history: list[dict[str, Any]], person: str, told: Any) -> str | None:
    """The day an action first went to `person`: the first day the ledger records for them as told, else the day they
    were last told (none when they weren't)."""
    start: str | None = None
    for row in history:
        if row["field"] != "told":
            continue
        after = row["after"] or {}
        # Taking the telling back (Undo) starts the wait over.
        start = (start or str(after[person])) if person in after else None
    return start or (str(told) if told else None)


def _moved_after(rows: list[dict[str, Any]], sent: str) -> bool:
    """Whether a record was put under another project after it went out."""
    return any(row["version"] > 1 and row["at"] > sent for row in rows)


def _settled_since_sent(store: Store, here: tzinfo) -> list[dict[str, Any]]:
    """Every question answered and every action done that had gone out to someone: for each, the person, its
    record, the day it went to them (`sent_on`: a question's own, an action's first told day), its text and the day it
    was settled."""
    view = store.read()
    out: list[dict[str, Any]] = []
    answered = view.field_changes("question", ("status",))
    moved_questions = view.field_changes("question", ("projects",))
    for q in view.list("question"):
        d = q.data
        if d["status"] != "answered" or not d.get("sent_at"):
            continue
        closed = [row for row in answered.get(q.id, []) if row["after"] == "answered"]
        if closed:
            out.append(
                {
                    "kind": "question",
                    "id": q.id,
                    "person": d["to"],
                    "record": q,
                    "text": d["title"],
                    "sent_on": _day(str(d["sent_at"]), here),
                    "moved": _moved_after(moved_questions.get(q.id, []), str(d["sent_at"])),
                    "on": _day(closed[-1]["at"], here),
                }
            )
    finished = view.field_changes("action", ("status", "told"))
    moved_actions = view.field_changes("action", ("project",))
    for a in view.list("action"):
        d = a.data
        if d["status"] != "done":
            continue
        rows = finished.get(a.id, [])
        closed = [row for row in rows if row["field"] == "status" and row["after"] == "done"]
        if not closed:
            continue
        for person in d.get("told") or {}:
            first = next(
                (row for row in rows if row["field"] == "told" and person in (row["after"] or {})),
                None,
            )
            out.append(
                {
                    "kind": "action",
                    "id": a.id,
                    "person": person,
                    "record": a,
                    "text": d["text"],
                    "sent_on": str(first["after"][person]) if first else str(d["told"][person]),
                    "moved": _moved_after(moved_actions.get(a.id, []), first["at"] if first else ""),
                    "on": _day(closed[-1]["at"], here),
                }
            )
    return out


def _left_out(
    s: Section, settled: list[dict[str, Any]], side_of: Callable[[Any], Any] | None, messages: list[dict[str, Any]]
) -> list[LeftOut]:
    """What went out to this person in the same message as the nudge's items and has been settled since: `messages` are
    the ones kept as they went. With a section per side (`side_of` says which one a record is on), each side has its own
    message, so only what went out in it and is on this section's side is named; what is on no side is named in the
    section for no side alone. What no kept message holds is placed by its side, when it hasn't been moved since."""
    nudge = s.nudge
    if nudge is None:
        return []
    days = {q["sent"] for q in s.questions if q["id"] in nudge.question_ids and q["sent"]}
    days |= {a["first_told"] for a in s.actions if a["id"] in nudge.action_ids and a.get("first_told")}
    theirs = [m for m in messages if m.get("person") == s.person]
    asked = {("question", i) for i in nudge.question_ids} | {("action", i) for i in nudge.action_ids}

    def held(message: dict[str, Any]) -> set[tuple[str, str]]:
        return {("question", i) for i in message["questions"]} | {("action", i) for i in message["actions"]}

    def together(x: dict[str, Any]) -> bool:
        if side_of is None:  # one reminder follows all that went out that day
            return True
        went = [held(m) for m in theirs if (x["kind"], x["id"]) in held(m)]
        if went:
            return any(m & asked for m in went)
        return not x["moved"]

    found = [
        LeftOut(x["kind"], x["id"], x["text"], x["on"])
        for x in settled
        if x["person"] == s.person
        and x["sent_on"] in days
        and (side_of is None or side_of(x["record"]) == s.side)
        and together(x)
    ]
    return sorted(found, key=lambda x: (x.on, x.id))


def _left_out_before(item: dict[str, Any], *words: str) -> bool:
    """Whether the assistant's words for this item lost a value when they were kept, and still have the gap."""
    return bool(item.get("secret_left_out")) and any(secrets_kept.GAP in w for w in words)


def _outgoing(item: dict[str, Any], text: str, outward: secrets_kept.Door) -> dict[str, Any]:
    """The words of an item as they go to its person, for the message and the table that is copied in place of it."""
    return {
        "text": text,
        "project_name": outward.name(item.get("project_name") or ""),
        "side_name": outward.name(item.get("side_name") or "") or None,
        "links": [
            {**link, "label": outward.name(link["label"]), "url": outward.address(link["url"])}
            for link in item["links"]
        ],
    }


def compose(s: Section, cfg: Config, people: People, outward: secrets_kept.Door) -> str:
    """The first message to one person: their questions, as they were checked when each was asked, and the to-dos that
    are theirs, with no password or code in any of it but what the person wrote in a question themselves
    (`secret_left_out` says when one was left out)."""
    words = cfg.language.messages
    s.secret_left_out = False
    questions = [q for q in s.questions if q["status"] == "open"]
    actions = [a for a in s.actions if a["to_send"]]
    if not questions and not actions:
        return ""
    outward.looked()
    gap = False
    lines = [greetings.opening(cfg, people, s.person), ""]
    for n, q in enumerate(questions, 1):
        prefix = f"{n}. " if len(questions) > 1 else ""
        mine = q.get("typed") or ()
        title, text = (q[f] if f in mine else outward(q[f]) for f in ("title", "text"))
        gap = gap or _left_out_before(q, title, text)
        q["outgoing"] = _outgoing(q, title, outward)
        lines.append(prefix + plain_dates(title, words.date_format))
        if text:
            lines.append(plain_dates(text, words.date_format))
        lines += [f"{link['label']}: {link['url']}" for link in q["outgoing"]["links"]]
        lines.append("")
    if actions:
        lines.append(words.actions_heading)
        for a in actions:
            a["outgoing"] = _outgoing(a, outward(a["to_them"]), outward)
            bits = [a["outgoing"]["project_name"]] if a["project_name"] else []
            if a["due"] and not a.get("due_check"):
                bits.append("due " + day_words(date.fromisoformat(a["due"]), words.date_format))
            text = plain_dates(a["outgoing"]["text"], words.date_format)
            gap = gap or _left_out_before(a, text)
            lines.append(f"- {text}" + (f" ({', '.join(bits)})" if bits else ""))
        lines.append("")
    lines.append(words.closing)
    s.secret_left_out = outward.looked() or gap
    return "\n".join(lines)


def compose_nudge(s: Section, cfg: Config, people: People, today: date, outward: secrets_kept.Door) -> Nudge | None:
    """The follow-up message for one person, built from the settings' wording with no AI run: only what is still
    waiting and due a follow-up, numbered, with when it was first asked and an overdue due date said as a fact. A second
    or later follow-up lists only the longest-waiting few and asks who else to ask, or for a date. None when nothing is
    due.

    It says "my note on {date}" only for what the record shows the person sent: a question marked sent, or a to-do
    marked told, on the day it first went out. A promise made to the person that the person never wrote about is
    followed up in words that fit it (what they said), with the day it was said or received when the record has one;
    with no such day, when the list mixes the two, or when what it lists went out on different days, no day is said at
    all."""
    words = cfg.language.messages
    shown = lambda day: day_words(date.fromisoformat(str(day)), words.date_format)  # noqa: E731
    due = [
        *(("question", q["id"], q["title"], q["chases"], q["sent"], None, None) for q in s.questions if q["chase_due"]),
        *(
            (
                "action",
                a["id"],
                a["to_them"],
                a["chases"],
                a.get("first_told") or a["told"],
                None if a["due_check"] else a["due"],
                a.get("said_on"),
            )
            for a in s.actions
            if a["chase_due"]
        ),
    ]
    if not due:
        return None
    round_ = 1 + max(item[3] for item in due)
    if round_ > 1:
        due = sorted(due, key=lambda item: (-item[3], item[4] or item[6] or "9999", item[2]))[
            : cfg.ui.followups.second_nudge_items
        ]
    # The day the person first sent a note about each, when the record shows they did; and the day a promise was said.
    # A day is named only when it is true of everything listed.
    noted = [item[4] for item in due]
    said = [item[6] for item in due]
    first = noted[0] if len(set(noted)) == 1 else None
    promised = said[0] if len(set(said)) == 1 else None
    lines = [greetings.opening(cfg, people, s.person), ""]
    if round_ > 1:
        lines.append(words.nudge_second_intro.format(date=shown(first)) if first else words.nudge_second_intro_undated)
    elif first:
        if len(due) == 1:
            lines.append(words.nudge_intro_one.format(date=shown(first)))
        else:
            lines.append(words.nudge_intro.format(count=len(due), date=shown(first)))
    elif promised:
        if len(due) == 1:
            lines.append(words.nudge_promise_intro_one.format(date=shown(promised)))
        else:
            lines.append(words.nudge_promise_intro.format(count=len(due), date=shown(promised)))
    elif len(due) == 1:
        lines.append(words.nudge_promise_intro_one_undated)
    else:
        lines.append(words.nudge_promise_intro_undated.format(count=len(due)))
    lines.append("")
    outward.looked()
    gap = False
    typed = {q["id"] for q in s.questions if "title" in (q.get("typed") or ())}
    items = {("question", q["id"]): q for q in s.questions} | {("action", a["id"]): a for a in s.actions}
    for n, (kind, item, text, _chases, _asked, due_on, _said) in enumerate(due, 1):
        text = plain_dates(text if kind == "question" and item in typed else outward(text), words.date_format)
        gap = gap or _left_out_before(items[kind, item], text)
        line = f"{n}. {text}" if len(due) > 1 else text
        if kind == "action" and due_on and date.fromisoformat(str(due_on)) < today:
            line += " " + words.nudge_overdue.format(date=shown(due_on))
        elif kind == "action" and due_on and len(due) > 1:
            line += " " + words.nudge_due.format(date=shown(due_on))
        lines.append(line)
    lines.append("")
    only_promises = round_ == 1 and not any(noted)
    if round_ > 1:
        ask = words.nudge_second_ask
    elif only_promises and all(item[5] and date.fromisoformat(str(item[5])) >= today for item in due):
        # They have said the day: they are asked whether it stands, never when to expect it.
        ask = (
            words.nudge_promise_ask_dated
            if len(due) > 1
            else words.nudge_promise_ask_dated_one.format(date=shown(due[0][5]))
        )
    elif only_promises:
        ask = words.nudge_promise_ask if len(due) > 1 else words.nudge_promise_ask_one
    else:
        ask = words.nudge_ask if len(due) > 1 else words.nudge_ask_one
    lines.append(ask)
    lines += ["", words.closing]
    return Nudge(
        "\n".join(lines),
        round_,
        [item[1] for item in due if item[0] == "question"],
        [item[1] for item in due if item[0] == "action"],
        secret_left_out=outward.looked() or gap,
    )


def message_where(cfg: Config, name: str) -> str:
    """Where a message to one person sits, for the reason a message is held back."""
    return cfg.language.messages.withheld_where.format(name=name)


def _guard_sent_text(store: Store, cfg: Config, person: str, text: str | None) -> None:
    """A message that goes to someone else is refused while it names the assistant (the send step; design 6.12)."""
    if text is None or person == People(store, cfg).pm:
        return
    where = message_where(cfg, People(store, cfg).name(person))
    outward.check_outgoing(store.read(), cfg, {where: text})


@dataclass(frozen=True)
class Held:
    """What a follow-up message held when it was copied: each question and action by id with the version it had, and
    the message as it was drafted then. `as_copied` is the person's answer that the items which changed since went
    out as they were copied, so they are marked whatever their version is now."""

    questions: dict[str, int] = field(default_factory=dict)
    actions: dict[str, int] = field(default_factory=dict)
    message: str | None = None
    as_copied: bool = False


#: The channel a copied message goes by, part of what a Copy is bound to.
COPY_CHANNEL = "copy"

#: The header the answer carries when a copy no longer matches, so the screen offers copying again.
COPY_AGAIN = "copy-again"


class FollowUpError(ValueError):
    """A chase or a finish that can't be recorded; the message says why in plain words."""


class CopyVoided(FollowUpError):
    """The message changed since it was copied (or was never copied), so what the person says went out is not what the
    Copy covered. The screen offers copying again, or saying what was actually sent."""


@dataclass(frozen=True)
class CopyClaim:
    """What the person's Copy kept: the exact words copied and the fingerprint of what they were bound to then
    (`copy_basis`). `reconciled` is the person saying the words they attest are what they actually sent elsewhere; the
    Copy is then not required, and exactly those words are recorded."""

    copied_text: str | None = None
    basis: str | None = None
    reconciled: bool = False


def material(text: str) -> str:
    """A message for comparing what was copied with what is said to have gone out: line endings unified, trailing
    spaces stripped and runs of spaces or tabs collapsed. Case, words and punctuation all count."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(re.sub(r"[ \t]+", " ", line).rstrip(" ") for line in lines)


def copy_basis(view: Any, section: Section, *, chase: bool = False) -> str:
    """The fingerprint a Copy is bound to besides the words: the recipient's id and how to reach them (the addresses
    the message is for), the sides the message carries information from, and the channel. The first message and the
    chase each have their own (the chase carries what it lists). The one function the screen's view and the check
    both use."""
    person = view.get("person", section.person)
    reach = sorted({v.strip().casefold() for v in all_values(person.data.get("how_to_reach") if person else None)})
    sides_of: set[str] = set()
    unknown = False
    for q in message_questions(section, follow_up=chase):
        found = view.get("question", q["id"])
        if found is not None:
            sides_of.update(found.data.get("added_sides") or [])
            unknown = unknown or bool(found.data.get("sides_unknown"))
    parts = {
        "person": section.person,
        "reach": reach,
        "sides": sorted(sides_of),
        "unknown": unknown,
        "channel": COPY_CHANNEL,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def check_copy(
    view: Any, cfg: Config, section: Section | None, text: str | None, claim: CopyClaim, *, chase: bool = False
) -> None:
    """The one check for a message said to have been sent: it is the message that was copied. Refused (in the owner's
    words) when the words attested differ materially from the words copied, or when the recipient, how to reach them,
    the sides or the channel changed since the copy. A person who says what they actually sent (`reconciled`) needs no
    Copy, but must give those words. A claim with neither a Copy nor that is refused."""
    if claim.reconciled:
        if not (text or "").strip():
            raise CopyVoided(sides.word(cfg, "followups.reconcile_empty"))
        return
    if claim.copied_text is None or claim.basis is None:
        raise CopyVoided(sides.word(cfg, "followups.copy_missing"))
    changed = text is not None and material(text) != material(claim.copied_text)
    if not changed and section is not None:
        changed = claim.basis != copy_basis(view, section, chase=chase)
    if changed:
        raise CopyVoided(sides.word(cfg, "followups.copy_changed"))


def mark_sent(
    store: Store,
    cfg: Config,
    person: str,
    *,
    sent_text: str | None = None,
    now: datetime | None = None,
    held: Held | None = None,
    copy: CopyClaim | None = None,
    by_side: bool = False,
    side: str | None = None,
) -> dict[str, Any]:
    """Record that a message to the person went out. With `by_side`, the message is the one for `side` and only that
    side's items are marked. With `held` (what the message held when it was copied), only the
    questions and actions it held are marked: one that arrived since stays to send, and one that changed since is not
    marked but given back in `changed`, for the person to say whether it went as copied. Without `held`, everything to
    send to the person now is marked. If the person edited the message as it was drafted when they copied it, that is
    recorded as a quality signal; an item that arrived or changed after the copy is no edit of theirs. Returns the
    counts and the ids, which `unmark_sent` takes, with `changed` and how many `arrived`."""
    now = now or datetime.now(UTC)
    today = local_day(now, zone(cfg))
    _guard_sent_text(store, cfg, person, sent_text)
    current = section_of(store, cfg, today, person, by_side=by_side, side=side)
    counts: dict[str, Any] = {
        "questions": 0,
        "actions": 0,
        "question_ids": [],
        "action_ids": [],
        "changed": [],
        "arrived": 0,
    }
    if current is not None and current.sides_problem:
        # The message carries information from sides the person hasn't allowed: it is not offered to copy, so it
        # can't be marked sent either (the same words as the approval card).
        raise FollowUpError(current.sides_problem)
    if copy is not None:
        check_copy(store.read(), cfg, current, sent_text, copy)
        if sent_text is None:
            # Nothing is recorded as sent but the words that were copied, never the draft as it stands now.
            sent_text = copy.copied_text
    if current is None:
        return counts

    def covered(kind: str, row: dict[str, Any], version: int, text: str) -> bool:
        """Whether the message that went out held this item as it is now."""
        if held is None:
            return True
        copied = (held.questions if kind == "question" else held.actions).get(row["id"])
        if copied is None:
            counts["arrived"] += 1
            return False
        if copied != version and not held.as_copied:
            counts["changed"].append({"kind": kind, "id": row["id"], "text": text})
            return False
        return True

    def went_before_its_pause(row: dict[str, Any]) -> bool:
        """Whether a to-do that isn't to send now, being paused, was in the message when the person copied it."""
        return held is not None and row["id"] in held.actions and row["on_hold"] is not None and not row["out"]

    with store.transaction() as tx:
        for q in current.questions:
            if q["status"] == "open":
                rec = tx.get("question", q["id"])
                if not covered("question", q, rec.version, q["title"]):
                    continue
                tx.update(
                    "question", q["id"], {"status": "sent", "sent_at": now.isoformat()}, _PM, read_version=rec.version
                )
                counts["questions"] += 1
                counts["question_ids"].append(q["id"])
        for a in current.actions:
            if a["to_send"] or went_before_its_pause(a):
                rec = tx.get("action", a["id"])
                if not covered("action", a, rec.version, a["text"]):
                    continue
                told = {**rec.data.get("told", {}), person: today.isoformat()}
                if person in rec.data.get("told", {}):
                    # Told before and changed since: clear the old day first, so telling again on the same day is
                    # still a change in the ledger and the action no longer counts as changed since it was told.
                    cleared = {k: v for k, v in rec.data["told"].items() if k != person}
                    rec = tx.update("action", a["id"], {"told": cleared}, _PM, read_version=rec.version)
                tx.update("action", a["id"], {"told": told}, _PM, read_version=rec.version)
                counts["actions"] += 1
                counts["action_ids"].append(a["id"])
    # The edit is measured against the message as it stood when it was copied, where that is known: what was drafted
    # since is not something the person changed. Their answer about changed items is no second look at the words.
    drafted = held.message if held is not None and held.message is not None else current.message
    answered = held is not None and held.as_copied
    if sent_text is not None and not answered and normalize(sent_text) != normalize(drafted):
        changeset, run = _written_by(store, counts["question_ids"])
        signal(
            store,
            "draft_edited",
            [person, *counts["question_ids"]],
            note=sent_text,
            now=now,
            changeset=changeset,
            run=run,
        )
    if counts["questions"] or counts["actions"]:
        # What the person copied is kept as it was used, for matching the message that reaches the sent folder. Items
        # the person says went as copied belong to the copy that message already made.
        sent_version.record_copy(
            store,
            "follow_up",
            person,
            drafted if sent_text is None else sent_text,
            questions=counts["question_ids"],
            actions=counts["action_ids"],
            now=now,
            same_message=answered,
        )
    return counts


def _written_by(store: Store, question_ids: list[str], kind: str = "question") -> tuple[str | None, str | None]:
    """The changeset and the AI run that wrote these questions (or, with `kind`, these records), when they all came from
    the same one; None for what they don't share (records from different runs, or made by no run)."""
    view = store.read()
    made = [next((e["changeset"] for e in view.ledger(kind=kind, record_id=qid)), None) for qid in question_ids]
    runs = []
    for changeset in made:
        record = view.get("changeset", changeset) if changeset else None
        runs.append(record.data.get("run") if record is not None else None)
    return (made[0] if len(set(made)) == 1 else None), (runs[0] if len(set(runs)) == 1 else None)


def unmark_sent(
    store: Store, person: str, question_ids: list[str], action_ids: list[str], *, forget_copy: bool = True
) -> None:
    """Undo a Mark sent: the questions are open again and the person is no longer marked as told, and the copy it kept
    is forgotten unless `forget_copy` is False (the person's own answer that it never went keeps it, settled). If the
    message was edited before it was marked sent, what the assistant would have learned from the edit is dropped with
    it."""
    view = store.read()
    stamps = [
        found.data["sent_at"]
        for qid in question_ids
        if (found := view.get("question", qid)) is not None and found.data.get("sent_at")
    ]
    with store.transaction() as tx:
        for qid in question_ids:
            rec = tx.get("question", qid)
            if rec is not None and rec.data["status"] == "sent":
                tx.update("question", qid, {"status": "open", "sent_at": None}, _PM, read_version=rec.version)
        for aid in action_ids:
            rec = tx.get("action", aid)
            if rec is not None and person in rec.data.get("told", {}):
                told = {k: v for k, v in rec.data["told"].items() if k != person}
                tx.update("action", aid, {"told": told}, _PM, read_version=rec.version)
    if forget_copy:
        sent_version.forget_copy(store, person, question_ids, action_ids)
    if stamps:
        learn.net_out(store, "draft_edited", [person], at=stamps)


def mark_followed_up(
    store: Store,
    cfg: Config,
    person: str,
    question_ids: list[str],
    action_ids: list[str],
    *,
    sent_text: str | None = None,
    now: datetime | None = None,
    held: Held | None = None,
    copy: CopyClaim | None = None,
    by_side: bool = False,
    side: str | None = None,
) -> dict[str, Any]:
    """Record that the follow-up went to `person` (with `by_side`, the follow-up for `side`): today is added to each
    question's and action's chases, so the wait for an answer starts again while a question keeps when it was first
    sent. Edited before sending, the message is recorded as a quality signal, as an edited first message is. Returns
    what `unmark_followed_up` takes."""
    now = now or datetime.now(UTC)
    day = local_day(now, zone(cfg))
    today = day.isoformat()
    _guard_sent_text(store, cfg, person, sent_text)
    current = section_of(store, cfg, day, person, by_side=by_side, side=side)
    drafted = current.nudge.text if current is not None and current.nudge is not None else None
    _check_follow_up(store, cfg, current, person, question_ids, action_ids)
    if copy is not None:
        check_copy(store.read(), cfg, current, sent_text, copy, chase=True)
        if not copy.reconciled:
            if held is None:
                raise CopyVoided(sides.word(cfg, "followups.copy_missing"))
            _check_held_versions(store, cfg, held, question_ids, action_ids)
        if sent_text is None:
            sent_text = copy.copied_text
    previous: dict[str, str | None] = {}
    with store.transaction() as tx:
        for qid in question_ids:
            rec = tx.get("question", qid)
            if rec is None or rec.data["status"] != "sent" or rec.data["to"] != person:
                raise FollowUpError("that question isn't waiting for an answer")
            chases = [*(rec.data.get("followed_up") or []), today]
            tx.update("question", qid, {"followed_up": chases}, _PM, read_version=rec.version)
        for aid in action_ids:
            rec = _owned_open_action(tx, aid, person)
            previous[aid] = str(rec.data["told"][person]) if rec.data.get("told", {}).get(person) else None
            chases = dict(rec.data.get("followed_up") or {})
            chases[person] = [*chases.get(person, []), today]
            told = {**rec.data.get("told", {}), person: today}
            tx.update("action", aid, {"followed_up": chases, "told": told}, _PM, read_version=rec.version)
    signal_at = None
    if sent_text is not None and drafted is not None and normalize(sent_text) != normalize(drafted):
        changeset, run = _written_by(store, question_ids)
        signal(store, "draft_edited", [person, *question_ids], note=sent_text, now=now, changeset=changeset, run=run)
        signal_at = now.isoformat()
    return {
        "questions": len(question_ids),
        "actions": len(action_ids),
        "question_ids": question_ids,
        "action_ids": action_ids,
        "on": today,
        "previous_told": previous,
        "signal_at": signal_at,
    }


def _check_held_versions(store: Store, cfg: Config, held: Held, question_ids: list[str], action_ids: list[str]) -> None:
    """A chase marks only what its copied message listed, as it stood: an item that changed since the copy (its words,
    its date) is not what went out, so the person looks at the follow-up again."""
    view = store.read()
    for kind, ids, versions in (("question", question_ids, held.questions), ("action", action_ids, held.actions)):
        for found in ids:
            rec = view.get(kind, found)
            if rec is None or versions.get(found) != rec.version:
                raise CopyVoided(sides.word(cfg, "followups.copy_changed"))


def _check_follow_up(
    store: Store, cfg: Config, current: Section | None, person: str, question_ids: list[str], action_ids: list[str]
) -> None:
    """A follow-up is checked as the first message was: what it chases must be what the follow-up lists now, for this
    person, and what it draws on must still be allowed. An item whose source is now limited to a group without them, one
    no longer due, or one that is not the person's is refused, and so is a question whose words, recipient or sides
    changed since the person allowed it: they allow it again (the same tick as before) before it can be copied or marked
    sent. Raises FollowUpError in the approval card's words."""
    listed = current.nudge if current is not None else None
    left_out = {(x["kind"], x["id"]): x for x in (current.limited if current is not None else [])}
    for kind, ids, due in (
        ("question", question_ids, listed.question_ids if listed else []),
        ("action", action_ids, listed.action_ids if listed else []),
    ):
        for found in ids:
            if (kind, found) in left_out:
                x = left_out[(kind, found)]
                raise FollowUpError(
                    sides.word(cfg, "followups.chase_limited").format(
                        name=current.name if current else person, text=x["text"], names=x["limited_to"]
                    )
                )
            if found not in due:
                raise FollowUpError(sides.word(cfg, "followups.chase_changed"))
    chased = listed is not None and any(q in listed.question_ids for q in question_ids)
    if current is not None and current.nudge_sides_problem and chased:
        raise FollowUpError(current.nudge_sides_problem)


def unmark_followed_up(
    store: Store,
    person: str,
    question_ids: list[str],
    action_ids: list[str],
    *,
    on: str,
    previous_told: dict[str, str | None],
    signal_at: str | None = None,
) -> None:
    """Take back a follow-up marked as sent on day `on`: each chase leaves the questions and actions, and an action's
    told day goes back to what it was. What the assistant would have learned from an edit of the message goes with
    it."""
    with store.transaction() as tx:
        for qid in question_ids:
            rec = tx.get("question", qid)
            if rec is None:
                continue
            days = [str(d) for d in rec.data.get("followed_up") or []]
            if on in days:
                days.remove(on)
            tx.update("question", qid, {"followed_up": days}, _PM, read_version=rec.version)
    for aid in action_ids:
        undo_follow_up(store, aid, person, on, previous_told.get(aid))
    if signal_at:
        learn.net_out(store, "draft_edited", [person], at=[signal_at])


def _owned_open_action(tx: Any, action_id: str, person: str) -> Any:
    rec = tx.get("action", action_id)
    if rec is None or rec.data["status"] != "open":
        raise FollowUpError("that action isn't open")
    if person not in [o["person"] for o in rec.data.get("owners", [])]:
        raise FollowUpError("that person doesn't own the action")
    return rec


def follow_up(
    store: Store, action_id: str, person: str, *, now: datetime | None = None, here: tzinfo = UTC
) -> dict[str, str | None]:
    """Record that the PM chased `person` about an open action: today is added to the action's chases and counts as
    told again, so the waiting count starts over. The action stays open. Returns the day recorded and the told day it
    replaced, which `undo_follow_up` takes. The day is the one where the person is (`here`)."""
    today = local_day(now or datetime.now(UTC), here).isoformat()
    with store.transaction() as tx:
        rec = _owned_open_action(tx, action_id, person)
        previous = rec.data.get("told", {}).get(person)
        chases = dict(rec.data.get("followed_up") or {})
        chases[person] = [*chases.get(person, []), today]
        told = {**rec.data.get("told", {}), person: today}
        tx.update("action", action_id, {"followed_up": chases, "told": told}, _PM, read_version=rec.version)
    return {"on": today, "previous_told": str(previous) if previous else None}


def undo_follow_up(store: Store, action_id: str, person: str, on: str, previous_told: str | None) -> None:
    """Take back the chase recorded on day `on`: it leaves the action's chases and the told day goes back to what it
    was."""
    with store.transaction() as tx:
        rec = tx.get("action", action_id)
        if rec is None:
            return
        chases = dict(rec.data.get("followed_up") or {})
        days = [str(d) for d in chases.get(person, [])]
        if on in days:
            days.remove(on)
        if days:
            chases[person] = days
        else:
            chases.pop(person, None)
        told = dict(rec.data.get("told", {}))
        if previous_told:
            told[person] = previous_told
        else:
            told.pop(person, None)
        tx.update("action", action_id, {"followed_up": chases, "told": told}, _PM, read_version=rec.version)


def they_finished(store: Store, cfg: Config, action_id: str, person: str) -> int:
    """Close an open action because the PM was told `person` finished it: the work is credited to that person, and the
    PM is recorded as the one who reported it. Returns how many questions about it closed with it."""
    with store.transaction() as tx:
        rec = _owned_open_action(tx, action_id, person)
        credit = {"status": "done", "done_by": [person], "reported_by": People(store, cfg).pm}
        tx.update("action", action_id, credit, _PM, read_version=rec.version)
        next_one = None
        if rec.data.get("repeat"):
            from engine import repeats

            next_one = repeats.make_next(tx, rec, _PM, repeats.local_today(store, cfg), zone(cfg))
        asked = ended_questions.end(tx, action_id, _PM, done=True, next_one=next_one)
        return ended_questions.closed_count(tx, asked)


def _open_action(tx: Any, action_id: str) -> Any:
    rec = tx.get("action", action_id)
    if rec is None or rec.data["status"] != "open":
        raise FollowUpError("that action isn't open")
    return rec


def held_until_day(
    view: Any, held_for: dict[str, Any] | None, today: date, here: Any
) -> tuple[date | None, str | None]:
    """The day a held question comes back to To send, and the name of the meeting it waits for (None for a day).
    A calendar entry is read where it is now, so a moved meeting moves the day; a series is its first instance on or
    after the day the question was held. A meeting that no longer takes place, or that the person declined, passes the
    wait to the next one of its series. None when it names nothing that can be dated, or no meeting is left to wait
    for, which leaves the question where it is, in To send."""
    from engine.series import next_instance, span

    if not held_for:
        return None, None
    if held_for.get("on"):
        return date.fromisoformat(str(held_for["on"])), None
    entry = None
    if held_for.get("event"):
        entry = view.get("event", held_for["event"])
        if entry is not None and not stands(entry.data):
            was = span(entry.data, here)
            series = entry.data.get("series")
            entry = next_instance(view, series, was[0], here) if series and was else None
        name = entry.data["title"] if entry is not None else None
    elif held_for.get("series"):
        since = date.fromisoformat(str(held_for["since"])) if held_for.get("since") else today
        entry = next_instance(view, held_for["series"], since, here)
        found = view.get("series", held_for["series"])
        name = found.data["title"] if found is not None else None
    if entry is None:
        return None, None
    days = span(entry.data, here)
    return (days[0] if days else None), name


def _checked_hold(tx: Any, store: Store, held_for: dict[str, Any], today: date) -> dict[str, Any]:
    """A hold as it is kept (with the day it began), after checking that it can be dated and is after today."""
    new = {k: v for k, v in held_for.items() if v is not None}
    new.setdefault("since", today.isoformat())
    until, _ = held_until_day(tx, new, today, zone(store.plugins.cfg))
    if until is None:
        raise FollowUpError("that meeting has no day to wait for")
    if until <= today:
        raise FollowUpError("a question is held until a day after today")
    return new


def hold_question(
    store: Store, question_id: str, held_for: dict[str, Any] | None, *, today: date | None = None, here: tzinfo = UTC
) -> dict[str, Any] | None:
    """Hold an open question for a meeting or a day, or (with None) send it now. A meeting must be dated, and a day
    must be after today. Returns what it was held for before (or None), which putting it back takes."""
    today = today or local_day(datetime.now(UTC), here)
    with store.transaction() as tx:
        rec = tx.get("question", question_id)
        if rec is None or rec.data["status"] != "open":
            raise FollowUpError("only a question that hasn't gone out can be held")
        previous = rec.data.get("held_for")
        new = _checked_hold(tx, store, held_for, today) if held_for is not None else None
        tx.update("question", question_id, {"held_for": new}, _PM, read_version=rec.version)
    return previous


def hold_message(
    store: Store,
    person: str,
    held_for: dict[str, Any],
    *,
    today: date | None = None,
    here: tzinfo = UTC,
    by_side: bool = False,
    side: str | None = None,
) -> dict[str, dict[str, Any] | None]:
    """Hold a person's whole message (with `by_side`, the one for `side` alone) for a meeting or a day: every
    question in it that is ready to send, each by its own `held_for`, in one changeset. It leaves today's batch and
    comes back, numbered as before, on that day or the day of that meeting. An action has no hold of this kind and
    stays in what is left to send. Returns what each question was held for before (or None), keyed by id, which
    `restore_holds` takes."""
    today = today or local_day(datetime.now(UTC), here)
    mine = section_of(store, store.plugins.cfg, today, person, by_side=by_side, side=side)
    ids = [q["id"] for q in mine.questions if q["status"] == "open"] if mine is not None else []
    if not ids:
        raise FollowUpError("there is no question in that message to hold")
    with store.transaction() as tx:
        new = _checked_hold(tx, store, held_for, today)
        before: dict[str, dict[str, Any] | None] = {}
        for question_id in ids:
            rec = tx.get("question", question_id)
            if rec is None or rec.data["status"] != "open":
                raise FollowUpError("only a question that hasn't gone out can be held")
            before[question_id] = rec.data.get("held_for")
            tx.update("question", question_id, {"held_for": new}, _PM, read_version=rec.version)
    return before


def restore_holds(store: Store, holds: dict[str, dict[str, Any] | None]) -> None:
    """Put each question's hold back to exactly what `holds` says (None: not held), in one changeset: how undoing a held
    message works. A question that has gone out since is left as it is."""
    with store.transaction() as tx:
        for question_id, held_for in holds.items():
            rec = tx.get("question", question_id)
            if rec is not None and rec.data["status"] == "open":
                tx.update("question", question_id, {"held_for": held_for}, _PM, read_version=rec.version)


def put_on_hold(
    store: Store,
    action_id: str,
    waiting_for: str = "",
    *,
    on: str | None = None,
    until: date | None = None,
    now: datetime | None = None,
    here: tzinfo = UTC,
) -> dict[str, Any] | None:
    """Put an open action on hold, waiting for `waiting_for` (plain words), starting today. With `on` (a person, an
    action or a question) the hold names its blocker, the action is blocked, and the words, when none are given, are
    the blocker's name. With `until` (a day after today) it ends on its own at the start of that day in `here`. A
    signal records it as the person's own change. Returns what the action was waiting for before (or None), which
    `restore_hold` takes."""
    waiting_for = " ".join(waiting_for.split())
    if not waiting_for and not on:
        raise FollowUpError("say what it is waiting for")
    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        rec = _open_action(tx, action_id)
        if on is not None:
            if (why := blocker_problem(tx, action_id, on)) is not None:
                raise FollowUpError(why)
            if not waiting_for:
                named = blocker_of(tx, {"on": on}, ViewNames(tx))
                waiting_for = named.name if named is not None and named.name else on
        previous = rec.data.get("on_hold")
        if until is not None and until <= local_day(now, here):
            raise FollowUpError("pick a day after today for it to come back")
        hold = {"waiting_for": waiting_for, "since": local_day(now, here).isoformat()}
        if on is not None:
            hold["on"] = on
        if until is not None:
            from engine.blocked import hold_ends

            hold["until"] = hold_ends(until, here)
        tx.update("action", action_id, {"on_hold": hold}, _PM, read_version=rec.version)
    signal(store, "put_on_hold", [action_id], note=waiting_for, now=now)
    return previous


def take_off_hold(store: Store, action_id: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Take an open action off hold; it keeps its own due date. A signal records it as the person's own change.
    Returns what it was waiting for, which `restore_hold` takes."""
    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        rec = _open_action(tx, action_id)
        previous = rec.data.get("on_hold")
        if previous is None:
            raise FollowUpError("that action isn't on hold")
        tx.update("action", action_id, {"on_hold": None}, _PM, read_version=rec.version)
    signal(store, "taken_off_hold", [action_id], note=previous["waiting_for"], now=now)
    return previous


def restore_hold(store: Store, action_id: str, hold: dict[str, Any] | None) -> None:
    """Put an action's hold back to exactly `hold` (what it was, or None for off hold). It is how undoing a hold or a
    release works, and it records no signal: taking back the person's own change is not a correction."""
    with store.transaction() as tx:
        rec = tx.get("action", action_id)
        if rec is None:
            return
        tx.update("action", action_id, {"on_hold": hold}, _PM, read_version=rec.version)
