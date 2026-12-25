"""Reminders that reach a person who is away from the app (design 6.12): the engine drafts one act for each reminder
that comes due within the look-ahead, and keeps them true.

When the person has chosen an account (`steward.reminders.where` calendar or mail, and `where_account`) that can act,
each open to-do whose reminder time is within `look_ahead_hours` gets one act: an event with an alarm on the account's
own calendar, or a mail to the person's own address, worded by the core's reminder template
(`engine/reminder_content.py` works out the exact act). A reminder never goes out twice for one time, and one the person
took back isn't drafted again. A snooze, a cleared reminder, a to-do worded another way, or one that is done, dropped or
put on hold withdraws an act that hasn't gone out; it is drafted again as the to-do now is, when its time is due. An
event that already went to the person's own calendar is asked back the same way, while its alarm is still ahead. While
the person's standing yes stands and matches, the engine approves the act and the publisher sends it; otherwise the
draft waits in Waiting to go out for the person's own yes. All of that is decided by the applier's invariants
(`act-reminder`, `act-approval`), never here.

Under the standing yes an event goes ahead of its time, since its alarm rings by itself. A mail goes at the reminder
time while the app runs (`next_send` says when that is next), early only as the app shuts down (`before_leaving`), and
late when the app next runs after a sleep or a power cut.

"In the app's calendar" is not an act: the same pass keeps a to-do's reminder entry on the app's own calendar
(`engine/reminder_entries.py`), local data that needs no yes."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from engine import act_accounts, acts, reminder_content, reminder_entries, reminder_template, running, standing_yes
from engine.applier import apply_for_publisher, apply_for_reminders
from engine.blocked import standing_hold
from engine.config import Config
from engine.names import People
from engine.publisher import Publisher
from engine.storage import Store, StoreError
from engine.storage.store import id_number

log = logging.getLogger(__name__)

#: How the codes of a withdrawal the engine made itself start (`Act.why`); one the person took back has none.
_BY_ENGINE = "reminder_"

#: The states an act can still be withdrawn from (it hasn't gone out and isn't going now).
_WITHDRAWABLE = acts.EDITABLE


class ReminderActs:
    """One pass over the to-dos and the reminder acts. `now` is passed in, so tests never wait."""

    #: How long an event the calendar didn't give back waits before it is asked for again; twice as long each time.
    ASK_AGAIN = timedelta(minutes=5)

    def __init__(
        self,
        store: Store,
        cfg: Config,
        *,
        now: Callable[[], datetime] | None = None,
        publisher: Any = None,
        gaps: Callable[[], list[running.Gap]] | None = None,
    ):
        self.store, self.cfg = store, cfg
        #: The times the app is known not to have been running.
        self.gaps = gaps or (lambda: [])
        #: Events the calendar didn't give back: how often each was asked for, and when it is next.
        self._asked_back: dict[str, tuple[int, datetime]] = {}
        self.now = now or (lambda: datetime.now(UTC))
        self.publisher = publisher or Publisher(store, cfg, now=self.now)
        #: What was refused and isn't tried again until it changes: no changeset is written twice for the same thing.
        self._tried: set[tuple[Any, ...]] = set()

    # ---- what is set up ----------------------------------------------------------------------------------------------

    def enabled(self) -> bool:
        """Whether reminders are set up to go to an account that can carry them now."""
        where = self.cfg.steward.reminders
        return (
            where.where in reminder_content.FORMS
            and bool(where.where_account)
            and act_accounts.acting_on(self.cfg, where.where_account)
            and reminder_content.channel_for(self.store.plugins, where.where_account, where.where) is not None
        )

    # ---- the pass ----------------------------------------------------------------------------------------------------

    def sweep(self) -> bool:
        """Withdraw what no longer holds, draft what is due, approve under the standing yes and send what it approved.
        Returns whether anything changed."""
        changed = self.withdraw()
        changed = self.take_back() or changed
        changed = self.keep_calendar() or changed
        if self.enabled():
            changed = self.draft() or changed
            changed = self.approve() or changed
        return self.send() or changed

    def before_leaving(self, go_on: Callable[[], bool] = lambda: True) -> bool:
        """The app is shutting down: the reminders by mail that come due within the look-ahead go now, early, so a
        computer that is off can't miss them. `go_on` is asked before each one: a shutdown never waits for them all.
        What didn't go is sent late, when the app next runs."""
        changed = self.withdraw()
        if self.enabled():
            changed = self.draft() or changed
            for found in self._reminder_acts():
                if not go_on():
                    break
                if found.data["status"] in ("draft", "approved"):
                    changed = self.approve(early=True, only=found.id) or changed
                    changed = self.send(early=True, only=found.id) or changed
        return changed

    def next_send(self) -> datetime | None:
        """When the next reminder by mail goes under the standing yes: the first time ahead that an open to-do has a
        reminder at. None when there is none, or reminders don't go by mail on their own."""
        view = self.store.read()
        yes = standing_yes.active(view)
        if yes is None or yes.data["form"] != "mail" or not self.enabled():
            return None
        now = self.now()
        ahead = [
            at
            for a in view.shared_having("action", ("remind_at",))
            if a.data.get("remind_at")
            and a.data.get("status") == "open"
            and (at := reminder_content.instant(a.data["remind_at"])) > now
        ]
        return min(ahead, default=None)

    def _its_time(self, data: dict[str, Any], yes: Any, *, early: bool) -> bool:
        """Whether a reminder the standing yes covers goes now. An event goes ahead of its time and a mail at its time,
        or before it when `early` (the app is shutting down). One whose time had passed before the person said yes
        doesn't go under it."""
        at, now = reminder_content.instant(data["reminder_at"]), self.now()
        if at <= now:
            return at >= reminder_content.instant(yes.data["given_at"])
        return early or data["target"]["kind"] != "message"

    def _reminder_acts(self) -> list[Any]:
        return [a for a in self.store.read().list("act") if a.data.get("reminder")]

    def withdraw(self) -> bool:
        """Withdraw each reminder act that hasn't gone out whose to-do was snoozed, cleared, worded another way,
        finished, dropped or put on hold."""
        changed = False
        view = self.store.read()
        now = self.now()
        for found in self._reminder_acts():
            data = found.data
            if data["status"] not in _WITHDRAWABLE:
                continue
            why = reminder_content.gone_because(view, data, now)
            if (
                why is None
                and data.get("reminder_words")
                and data["reminder_words"]
                != reminder_content.words_key(self.store, self.cfg, view, view.get("action", data["reminder"]))
            ):
                why = "reworded"
            if why is None:
                continue
            try:
                apply_for_publisher(
                    self.store,
                    self.cfg,
                    {"op": "act.reminder_withdrawn", "id": found.id, "why": why, "at": self.now().isoformat()},
                    "A reminder act was withdrawn",
                )
                changed = True
            except StoreError as err:
                log.warning("Couldn't withdraw the reminder act %s: %s", found.id, err)
        return changed

    def take_back(self) -> bool:
        """Ask back each event a reminder put on the person's own calendar when its to-do was snoozed, cleared,
        finished, dropped or put on hold before the alarm. One the calendar didn't give back is asked for again after
        a wait, until its alarm has gone off."""
        changed = False
        view, now = self.store.read(), self.now()
        for found in self._reminder_acts():
            data = found.data
            if (
                data["status"] != "sent"
                or data["target"]["kind"] != "calendar"
                or data.get("sent_by") != "publisher"
                or reminder_content.instant(data["reminder_at"]) <= now
                or (why := reminder_content.gone_because(view, data, now)) is None
                or not act_accounts.acting_on(self.cfg, data.get("account") or "")
            ):
                continue
            channel = acts.channel_of(self.store.plugins, data["channel"])
            if channel is None or channel.undo is None:
                continue
            tries, again = self._asked_back.get(found.id, (0, now))
            if now < again:
                continue
            self._asked_back[found.id] = (tries + 1, now + self.ASK_AGAIN * 2**tries)
            try:
                if not data.get("undo_requested_at"):
                    apply_for_publisher(
                        self.store,
                        self.cfg,
                        {"op": "act.reminder_undo", "id": found.id, "why": why, "at": now.isoformat()},
                        "A reminder was asked back from the calendar",
                    )
                self.publisher.undo(found.id)
                changed = True
            except StoreError as err:
                log.warning("Couldn't take the reminder act %s off the calendar: %s", found.id, err)
        return changed

    def keep_calendar(self) -> bool:
        """Keep each to-do's reminder entry on the app's own calendar true. With the app's calendar chosen, an open
        to-do whose reminder time is still ahead gets its entry. Whatever the choice, an entry that is there follows its
        to-do: it moves with the reminder time, says the to-do's words, and is removed when the reminder was cleared or
        the to-do is done, dropped or on hold."""
        changed = False
        view = self.store.read()
        now = self.now()
        wanted = self.cfg.steward.reminders.where == "app"
        entries: dict[str, list[Any]] = {}
        for entry in view.list("event"):
            if entry.data.get("reminder"):
                entries.setdefault(entry.data["reminder"], []).append(entry)
        # Only a to-do with a reminder time, or one that has an entry, can need its entry made, moved or removed.
        with_time = {a.id: a for a in view.shared_having("action", ("remind_at",))}
        with_entry = {a.id: a for a in view.shared_among("action", entries)}
        for action in sorted({**with_time, **with_entry}.values(), key=lambda a: (id_number(a.id) or 0, a.id)):
            have = entries.get(action.id, [])
            at = reminder_entries.due_entry(view, action, now)
            title = reminder_content.title_of(action)
            moved = at is not None and bool(have) and reminder_content.instant(have[0].data["start"]) != at
            if at is None:
                cleared = bool(have) and (
                    action.data.get("status") != "open"
                    or standing_hold(view, action.data, now=now)
                    or not action.data.get("remind_at")
                )
                at_op = None if cleared else False
            else:
                needed = moved or have[0].data["title"] != title if have else wanted
                at_op = at if needed else False
            if at_op is False or ("entry", action.id, at_op, title) in self._tried:
                continue
            try:
                apply_for_reminders(
                    self.store,
                    self.cfg,
                    {
                        "op": "reminder.entry",
                        "action": action.id,
                        **({"at": at_op.isoformat()} if at_op is not None else {}),
                    },
                    "A reminder left the calendar"
                    if at_op is None
                    else "A reminder on the calendar was reworded"
                    if have and not moved
                    else "A reminder moved on the calendar",
                )
                changed = True
            except StoreError as err:
                self._tried.add(("entry", action.id, at_op, title))
                log.warning("Couldn't keep the calendar entry for %s: %s", action.id, err)
        return changed

    def draft(self) -> bool:
        """Draft one act for each open to-do whose reminder time is within the look-ahead and has none yet, one the
        engine withdrew before it went out or took off the calendar aside. A mail the standing yes covers is drafted
        late too, when its time came a moment ago or while the app is known not to have been running."""
        changed = False
        where = self.cfg.steward.reminders
        now = self.now()
        until = now + timedelta(hours=where.look_ahead_hours)
        view = self.store.read()
        have = {
            (a.data["reminder"], reminder_content.instant(a.data["reminder_at"]))
            for a in self._reminder_acts()
            if a.data["status"] not in ("withdrawn", "undone")
            or not any(w.startswith(_BY_ENGINE) for w in a.data.get("why") or [])
        }
        yes = standing_yes.active(view) if where.where == "mail" else None
        gaps = self.gaps() if yes is not None else []
        person = People(self.store, self.cfg).pm
        if person is None:
            return False
        address = reminder_content.own_address(view, person) if where.where == "mail" else None
        channel = reminder_content.channel_for(self.store.plugins, where.where_account, where.where)
        if channel is None or (where.where == "mail" and not address):
            return False
        for action in view.list("action"):
            d = action.data
            if d.get("status") != "open" or standing_hold(view, d, now=now) or not d.get("remind_at"):
                continue
            at = reminder_content.instant(d["remind_at"])
            key = (action.id, at)
            tried = ("draft", *key, reminder_content.words_key(self.store, self.cfg, view, action))
            missed = (
                yes is not None
                and at < now
                and (now - at <= timedelta(minutes=where.late_after_minutes) or running.covers(gaps, at))
                and at >= reminder_content.instant(yes.data["given_at"])
            )
            if not (now <= at <= until or missed) or key in have or tried in self._tried:
                continue
            try:
                exp = reminder_content.expected(
                    self.store,
                    self.cfg,
                    view,
                    action,
                    at,
                    form=where.where,
                    account=where.where_account,
                    channel=channel,
                    person=person,
                    address=address,
                )
                apply_for_reminders(
                    self.store,
                    self.cfg,
                    {
                        "op": "act.draft",
                        "channel": exp.channel,
                        "target": exp.draft_target(),
                        "parts": exp.parts,
                        "template": exp.template,
                        "account": exp.account,
                        "reminder": {"action": action.id, "at": at.isoformat()},
                    },
                    "A reminder drafted",
                )
                changed = True
            except (StoreError, reminder_template.TemplateError) as err:
                self._tried.add(tried)
                log.warning("Couldn't draft the reminder for %s: %s", action.id, err)
        return changed

    def approve(self, *, early: bool = False, only: str | None = None) -> bool:
        """Approve, under the standing yes, each reminder draft that matches it, once it is its time to go
        (`_its_time`), so the yes is checked as it stands then. A draft that doesn't match stays for the person's own
        yes."""
        yes = standing_yes.active(self.store.read())
        if yes is None:
            return False
        changed = False
        for found in self._reminder_acts():
            if found.data["status"] != "draft" or ("approve", found.id, found.version, yes.id) in self._tried:
                continue
            if (only is not None and found.id != only) or not self._its_time(found.data, yes, early=early):
                continue
            view = self.store.read()
            try:
                apply_for_reminders(
                    self.store,
                    self.cfg,
                    {
                        "op": "act.approve",
                        "id": found.id,
                        "fingerprint": acts.current_fingerprint(view, self.store.plugins, found.data)[0],
                        "by_standing": yes.id,
                    },
                    "A reminder approved under your standing yes",
                    standing=True,
                )
                changed = True
            except StoreError as err:
                self._tried.add(("approve", found.id, found.version, yes.id))
                log.info("The reminder act %s waits for the person's own yes: %s", found.id, err)
        return changed

    def send(self, *, early: bool = False, only: str | None = None) -> bool:
        """Send each reminder act the standing yes approved, once it is its time to go and while that yes stands. The
        publisher recomputes what the yes covered first."""
        changed = False
        yes = standing_yes.active(self.store.read())
        for found in self._reminder_acts():
            approval = found.data.get("approved") or {}
            if found.data["status"] != "approved" or not approval.get("standing_yes"):
                continue
            if yes is None or yes.id != approval["standing_yes"] or (only is not None and found.id != only):
                continue
            if not self._its_time(found.data, yes, early=early):
                continue
            try:
                self.publisher.send(found.id)
                changed = True
            except StoreError as err:
                log.warning("Couldn't send the reminder act %s: %s", found.id, err)
        return changed


def goes_at(store: Store, cfg: Config, view: Any, people: People, act: Any) -> datetime | None:
    """When a reminder by mail that waits goes by itself, under the standing yes: at its own time. None for one the
    standing yes doesn't cover, which waits for the person's own yes, and for any other act."""
    data = act.data
    if data.get("made_by") != "reminders" or data["status"] not in ("draft", "approved") or not data.get("reminder_at"):
        return None
    yes = standing_yes.active(view)
    if yes is None or yes.data["form"] != "mail" or data["target"]["kind"] != "message":
        return None
    at = reminder_content.instant(data["reminder_at"])
    if at < reminder_content.instant(yes.data["given_at"]):
        return None
    return at if standing_yes.approval_problem(store, cfg, view, people, act, yes.id) is None else None
