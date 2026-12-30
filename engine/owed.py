"""The one state of something owed (design 6.9, 6.10, 6.33): for one person, whether an open to-do or question is to
send, waiting, due a follow-up, paused, put off or answered, with the reason and the day it rests on.

Everything that says one of these reads it here: the Follow-ups rows, their next step and next touch, the message to
copy, the follow-up, Today's lines, Top priorities, the to-dos list's "to send" and the promise rule (`promises.late`).
A reason to stay quiet therefore holds everywhere, and no second rule can bring back what this one left out.

The order is fixed. What the person put off is put off. What is on hold is paused, sent or not. What was never sent, or
changed since, is to send. An ending that waits for the person's yes, and real news since the last word to them,
answer it. Then the wait decides, and someone who is off today is followed up with once they are back. Reads only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, timedelta
from functools import cached_property
from typing import Any

from engine import action_reads, days_off, deferral, promises
from engine.blocked import holds_up, standing_hold
from engine.firm_due import firm_due
from engine.local_day import day_of

#: The states. Exactly one holds for an item and a person on a day.
TO_SEND, WAITING, CHASE_DUE, PAUSED, PUT_OFF, ANSWERED = (
    "to_send",
    "waiting",
    "chase_due",
    "paused",
    "put_off",
    "answered",
)

#: The fields of an action whose change, after a person was told, means they need telling again, and the field that
#: records who was told.
TOLD_FIELDS = ("text", "due", "told")


@dataclass(frozen=True)
class Owed:
    """How one item stands with one person. `why` names the rule that decided (never_told, changed, hold, held_for,
    put_off, ending, news, replies, dated, undated, question, late, holds_up, away) and `day` is the day it rests on:
    when a pause or a put-off ends, when the news came, else the last word either way. `next` is the first day a
    follow-up is due (none when nothing dates it), `last_word` the latest word to them or from them, `replies` how many
    replies since its line began didn't answer it, and `out` whether it is out with them: sent, or a promise they made
    themselves."""

    state: str
    why: str
    day: date | None = None
    next: date | None = None
    last_word: date | None = None
    replies: int = 0
    out: bool = True

    @property
    def to_send(self) -> bool:
        return self.state == TO_SEND

    @property
    def chase_due(self) -> bool:
        return self.state == CHASE_DUE


def changed_since_told(history: list[dict[str, Any]], person: str, current: dict[str, Any]) -> bool:
    """Whether an action's text or due date differs from what it was when `person` was last told. `history` is the
    ledger's changes to the action's text, due date and told days, oldest first. An action with no record of when the
    person was told, or of an earlier value, counts as unchanged."""

    def day(value: Any) -> str | None:
        return None if value is None else str(value)

    told_at = None
    for row in history:
        if row["field"] == "told" and day((row["after"] or {}).get(person)) != day((row["before"] or {}).get(person)):
            told_at = row["version"] if (row["after"] or {}).get(person) else None
    if told_at is None:
        return False
    for name in ("text", "due"):
        then = [row for row in history if row["field"] == name and row["version"] <= told_at]
        if then and day(then[-1]["after"]) != day(current.get(name)):
            return True
    return False


class Owing:
    """Reads the state of each item on one day (`today`) from one view, reading what the items share once. `made` gives
    the day an action was made (an undated promise nobody wrote about waits from it) and `pending` the items an ending
    waits on for the person's yes, when the caller has them already."""

    def __init__(
        self,
        view: Any,
        cfg: Any,
        pm: str | None,
        today: date,
        *,
        people: Any = None,
        here: Any = None,
        made: Callable[[str], date | None] | None = None,
        pending: set[str] | None = None,
    ):
        self.view, self.cfg, self.pm, self.today = view, cfg, pm, today
        self.people, self.here = people, here
        self._made = made or (lambda _id: None)
        self._pending = pending
        self._back: dict[str, date | None] = {}

    @cached_property
    def pending(self) -> set[str]:
        return promises.pending_endings(self.view) if self._pending is None else self._pending

    @cached_property
    def put_off(self) -> dict[str, tuple[date, str]]:
        """What the person put off, by id: the day it comes back and the signal that holds it."""
        return deferral.put_off(self.view, self.today)

    @cached_property
    def history(self) -> dict[str, list[dict[str, Any]]]:
        """The ledger's changes to what people were told, by action; empty when nobody was told anything."""
        told = any(a.data.get("told") for a in action_reads.open_only(self.view))
        return self.view.field_changes("action", TOLD_FIELDS) if told else {}

    @cached_property
    def held_up(self) -> dict[str, list[str]]:
        """The open actions each question and action holds up, by the blocker's id."""
        return holds_up(self.view, self.people, self.today)

    def back_on(self, person: str) -> date | None:
        """The day a person who is off today (away, or on a holiday) is next at work; none when they work today."""
        if person not in self._back:
            self._back[person] = days_off.back_on(self.view, self.cfg, person, self.today)
        return self._back[person]

    def told(self, record: Any, person: str) -> date | None:
        """The day the person was last told about an action as it stands now: none when they never were, or when its
        words or its day changed since, so they need telling again."""
        day = (record.data.get("told") or {}).get(person)
        if not day or changed_since_told(self.history.get(record.id, []), person, record.data):
            return None
        return date.fromisoformat(str(day))

    def hold(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """The hold an action still stands under today (`blocked.standing_hold`), or None."""
        return standing_hold(self.view, data, self.people, self.here, self.pm, today=self.today)

    def action(self, record: Any, person: str) -> Owed:
        """How an open action stands with one of its owners."""
        d = record.data
        told = self.told(record, person)
        out = told is not None or (person != self.pm and promises.is_promise(d))
        if out and (put := self.put_off.get(record.id)) is not None:
            return Owed(PUT_OFF, "put_off", day=put[0], next=put[0], last_word=told)
        if (hold := self.hold(d)) is not None:
            ends = day_of(hold["until"], self.here or UTC) if hold.get("until") else None
            return Owed(PAUSED, "hold", day=ends, last_word=told, out=out)
        if not out:
            changed = bool((d.get("told") or {}).get(person))
            return Owed(TO_SEND, "changed" if changed else "never_told", out=False)
        found = self._clock(record, told)
        if record.id in self.pending:
            return replace(found, state=ANSWERED, why="ending", next=None)
        return self._reached(self._early(record, person, found, theirs=found.last_word != told), person)

    def question(self, record: Any, *, held_until: date | None = None, heard: date | None = None) -> Owed:
        """How an open or sent question stands with the person it is for. `held_until` is the day an unsent one is held
        for, and `heard` the day of the latest reply that was read and left it open."""
        d = record.data
        if d["status"] == "open":
            if held_until is not None and held_until > self.today:
                return Owed(PUT_OFF, "held_for", day=held_until, next=held_until, out=False)
            return Owed(TO_SEND, "never_told", out=False)
        chased = [date.fromisoformat(str(c)) for c in d.get("followed_up") or []]
        sent = [day_of(d["sent_at"], self.here or UTC)] if d.get("sent_at") else []
        last = max(chased or sent, default=None)
        if (put := self.put_off.get(record.id)) is not None:
            return Owed(PUT_OFF, "put_off", day=put[0], next=put[0], last_word=last)
        theirs = last is not None and heard is not None and heard >= last
        if theirs:
            last = heard  # a word from them restarts the wait as a word to them does
        due = None if last is None else last + timedelta(days=self.cfg.ui.followups.question_after_days)
        state = CHASE_DUE if due is not None and due <= self.today else WAITING
        found = Owed(state, "question", day=last, next=due, last_word=last)
        if record.id in self.pending:
            return replace(found, state=ANSWERED, why="ending", next=None)
        return self._reached(self._early(record, d["to"], found, theirs=theirs), d["to"])

    def _clock(self, record: Any, told: date | None) -> Owed:
        """How long something out with someone has waited, from the word to them, the word from them and its day. With
        a day, it is due a follow-up from `action_due_within_days` before it, once `question_after_days` passed since
        the last word to them (or since it was promised, when nobody wrote about it); with none, after
        `undated_after_days` with no word either way. Real news answers a dated one until its day has passed, and one
        that is past it for as long as an undated one waits (a promise the person never wrote about then has its own
        quiet line). The first reply that doesn't answer restarts the wait once;
        a second brings the item back with the replies counted."""
        rule, today = self.cfg.ui.followups, self.today
        news = [(date.fromisoformat(str(n["on"])), bool(n.get("non_answer"))) for n in record.data.get("news") or []]
        last = max([*(on for on, _ in news), *([told] if told else [])], default=None)
        due = firm_due(record.data)

        def stands(state: str, why: str, day: date | None, when: date | None, replies: int = 0) -> Owed:
            return Owed(state, why, day=day, next=when, last_word=last, replies=replies)

        if due is None:
            made = self._made(record.id) if told is None else None
            since = max([d for d in (last, made) if d is not None], default=None)
            replies = sum(non and (told is None or on > told) for on, non in news)
            if replies >= 2:
                return stands(CHASE_DUE, "replies", since, today, replies)
            when = since + timedelta(days=rule.undated_after_days) if since is not None else today
            if when <= today:
                return stands(CHASE_DUE, "undated", since, when, replies)
            answered = any(on == since and not non for on, non in news)
            return stands(ANSWERED if answered else WAITING, "undated", since, when, replies)

        opens = due - timedelta(days=rule.action_due_within_days)
        sent_wait = told + timedelta(days=rule.question_after_days) if told else None
        when = max(opens, sent_wait) if sent_wait else opens
        if told is None and not news and (made := self._made(record.id)) is not None:
            # A promise nobody wrote about yet is left alone while it is new, but never past the day after it was due.
            when = max(opens, min(made + timedelta(days=rule.question_after_days), due + timedelta(days=1)))
            if today < when:
                return stands(WAITING, "dated", last, when)
        if today < opens:
            return stands(WAITING, "dated", last, when)
        past = due < today
        start = due if past else opens
        # Word from them from before the last word to them was taken into account when it was sent.
        real = max((on for on, non in news if not non and (told is None or on >= told)), default=None)
        replies = [on for on, non in news if non and on >= start]
        if real is not None and past and real >= due:
            again = real + timedelta(days=rule.undated_after_days) if told else None
            if again is None or today < again:
                return stands(ANSWERED, "news", real, again, len(replies))
        elif real is not None and not past:
            later = due + timedelta(days=1)
            again = later if real >= start else min(later, real + timedelta(days=rule.question_after_days))
            if today < again:
                return stands(ANSWERED, "news", real, max(again, sent_wait) if sent_wait else again, len(replies))
        if len(replies) == 1 and (again := replies[0] + timedelta(days=rule.action_due_within_days)) > today:
            return stands(WAITING, "news", replies[0], again, 1)
        if sent_wait is not None and today < sent_wait:
            return stands(WAITING, "dated", last, when, len(replies))
        if len(replies) >= 2:
            return stands(CHASE_DUE, "replies", replies[-1], today, len(replies))
        quiet = told is not None and last is not None and (today - last).days >= rule.question_after_days
        return stands(CHASE_DUE, "dated" if quiet or not past else "late", last or due, when, len(replies))

    @cached_property
    def pulled(self) -> dict[str, int]:
        """The blockers whose first follow-up comes due because of what they hold up, each with how many of those
        actions are overdue. A blocked action is never chased itself; its chase goes to the question or action that
        holds it up, which comes due as the blocked action's would have: one the person owes, once its date is within
        the follow-up window or past; one someone else owes and was told, by its own wait."""
        window = self.cfg.ui.followups.action_due_within_days
        found: dict[str, int] = {}
        for blocker, held in self.held_up.items():
            for action_id in held:
                record = self.view.get("action", action_id)
                due = firm_due(record.data)
                for owner in record.data.get("owners") or []:
                    if owner["person"] == self.pm:
                        would = due is not None and (due - self.today).days <= window
                    else:
                        told = self.told(record, owner["person"])
                        would = told is not None and self._clock(record, told).chase_due
                    if would:
                        found[blocker] = found.get(blocker, 0) + int(due is not None and due < self.today)
                        break
        return found

    def _early(self, record: Any, person: str, found: Owed, *, theirs: bool) -> Owed:
        """What holds up work that is due is followed up at once the first time. After a follow-up, or when the last
        word was from them (`theirs`), the ordinary wait of a question starts again."""
        if found.state != WAITING or found.last_word is None or person == self.pm or record.id not in self.pulled:
            return found
        chased = record.data.get("followed_up") or {}
        chased = chased if isinstance(chased, list) else chased.get(person)
        again = found.last_word + timedelta(days=self.cfg.ui.followups.question_after_days)
        if (chased or theirs) and self.today < again:
            return replace(found, next=min(found.next or again, again))
        return replace(found, state=CHASE_DUE, why="holds_up", next=self.today)

    def _reached(self, found: Owed, person: str) -> Owed:
        """Nothing falls due on a day the person is off: it does on the day they are back."""
        if not found.chase_due or (back := self.back_on(person)) is None:
            return found
        return replace(found, state=WAITING, why="away", next=back)
