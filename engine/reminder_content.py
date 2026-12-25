"""What a reminder act says and where it goes (design 6.12): the one place that works out the exact act for a to-do's
reminder, so the engine that drafts it and the invariant that lets a standing yes approve it read the same answer.

A reminder act goes only to the person themselves, in one of two forms on a signed-in account or a mailbox: a message
to their own address (`mail`), or an event with an alarm on the account's own calendar (`calendar`). Its words are the
core's reminder template rendered for the to-do, in the item's own form or, when the to-do is more sensitive than the
account may hold or holds a password or a code, the plain form. (A reminder in the app's own calendar is local data,
kept by `engine/reminder_entries.py`, and is no act.) Everything here reads."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

from engine import act_accounts, reminder_template
from engine.blocked import standing_hold
from engine.contacts import first_value
from engine.secrets_kept import found_in
from engine.today import zone

#: What the act's calendar says for the account's own calendar, which the account's channel resolves.
OWN_CALENDAR = "own"
#: The forms a reminder act takes: an event with an alarm on the account's own calendar, or a message to the person.
FORMS = ("calendar", "mail")
#: The levels a to-do's words may have, least sensitive first.
LEVELS = ("open", "internal", "restricted")
#: The kind of way of reaching a person the mail goes to.
ADDRESS_KIND = "email"
#: The time a reminder is looked at with when its to-do has none any more: its day is no part of what is looked for.
_SOME_DAY = "2000-01-03T09:00:00+00:00"


def root_of(store: Any) -> Path:
    """The workspace folder: the one that holds the store's database."""
    return Path(store.path).parent


def action_level(view: Any, action: Any) -> str:
    """How sensitive a to-do's words are: the most sensitive level of the saved input it came from, never below
    internal (a to-do the person made themselves is internal)."""
    levels = ["internal"]
    source = view.get("source", action.data["source"]) if action.data.get("source") else None
    if source is not None:
        levels.append(source.data.get("sensitivity") or "internal")
    return max((lv for lv in levels if lv in LEVELS), key=LEVELS.index)


def plain_needed(cfg: Any, level: str) -> bool:
    """Whether a to-do at this level goes out in the plain form: it is above what the account may hold."""
    return LEVELS.index(level) > LEVELS.index(cfg.steward.reminders.allowed_data)


def is_plain(store: Any, cfg: Any, view: Any, action: Any) -> bool:
    """Whether a reminder of this to-do says none of its words: they are above what the account may hold, or they hold
    a password or a code, which the reminder leaves in the app and still goes at its time. The reminder is looked at as
    it would go out, the template's own words included, by the look the yes takes (`engine/act_codes.py`): one with a
    value in it, the ones on file too, would never go."""
    if plain_needed(cfg, action_level(view, action)):
        return True
    try:
        rendered = reminder_template.render(
            root_of(store),
            text=str(action.data["text"]),
            at=instant(action.data.get("remind_at") or _SOME_DAY),
            tz=zone(cfg),
            app=cfg.workspace.name,
            plain=False,
        )
        parts = (rendered.subject, rendered.body, rendered.event_title)
    except reminder_template.TemplateError:
        parts = (title_of(action),)  # nothing goes out by a template that can't be read
    around = "\n".join(parts)
    return any(found_in(store, cfg, part, around) for part in parts)


def title_of(action: Any) -> str:
    """A to-do's words as a reminder's title, on one line."""
    return " ".join(str(action.data["text"]).split())


def words_key(store: Any, cfg: Any, view: Any, action: Any) -> str:
    """What a reminder of this to-do says of it, as a hash: its words, or nothing in the plain form, which gives none.
    A reminder drafted with another one no longer says what the to-do does."""
    words = "" if is_plain(store, cfg, view, action) else title_of(action)
    return sha256(words.encode("utf-8")).hexdigest()


def own_address(view: Any, person: str | None) -> str:
    """The person's own address as it stands now, lowercased; empty when the record holds none."""
    found = view.get("person", person) if person else None
    return first_value(found.data.get("how_to_reach") if found is not None else None, ADDRESS_KIND).lower()


def channel_for(plugins: Any, account: str, form: str) -> str | None:
    """The channel that carries a reminder in this form on this account: one that serves the kind of account and
    declares the action (a message's `send`, an event's `create`). None when the account has none."""
    kind, action = ("message", "send") if form == "mail" else ("calendar", "create")
    for name, channel in sorted(plugins.channels().items()):
        if channel.manual or not channel.accounts:
            continue
        if act_accounts.kind_of(account) in channel.accounts and channel.takes(kind, action):
            return name
    return None


def instant(value: Any) -> datetime:
    """A moment as an aware UTC datetime, from text or a datetime."""
    at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return at.astimezone(UTC)


@dataclass(frozen=True)
class Expected:
    """The exact reminder act for one to-do's reminder time on one account: what it is drafted as, and what the
    standing yes checks the act against."""

    channel: str
    account: str
    form: str
    template: dict[str, str]
    target: dict[str, Any]
    parts: dict[str, str]
    plain: bool

    def draft_target(self) -> dict[str, Any]:
        """The target as the draft op takes it."""
        return {key: value for key, value in self.target.items() if value not in (None, [])}


def gone_because(view: Any, act: Any, now: datetime) -> str | None:
    """Why a reminder act no longer reminds the person of anything: `ended` when its to-do is finished, dropped, on
    hold or gone, `moved` when the to-do's reminder was cleared or is at another time. None while it still does."""
    action = view.get("action", act["reminder"])
    if action is None or action.data.get("status") != "open" or standing_hold(view, action.data, now=now):
        return "ended"
    at = action.data.get("remind_at")
    return None if at and instant(at) == instant(act["reminder_at"]) else "moved"


def expected(
    store: Any,
    cfg: Any,
    view: Any,
    action: Any,
    at: Any,
    *,
    form: str,
    account: str,
    channel: str,
    person: str,
    address: str | None,
) -> Expected:
    """The reminder act for `action` at the reminder time `at`, in `form` on `account` through `channel`, to `person`
    (at `address`, for a mail). Raises `reminder_template.TemplateError` when the template can't be read."""
    root = root_of(store)
    moment = instant(at)
    plain = is_plain(store, cfg, view, action)
    rendered = reminder_template.render(
        root,
        text=str(action.data["text"]),
        at=moment,
        tz=zone(cfg),
        app=cfg.workspace.name,
        plain=plain,
    )
    template = {"name": reminder_template.NAME, "version": reminder_template.version(root)}
    if form == "mail":
        target: dict[str, Any] = {
            "kind": "message",
            "action": "send",
            "recipients": [{"person": person, "address": address, "kind": ADDRESS_KIND, "role": "to"}],
        }
        parts = {"subject": rendered.subject, "body": rendered.body}
    else:
        minutes = int(reminder_template.load(root)["event_minutes"])
        target = {
            "kind": "calendar",
            "action": "create",
            "calendar": OWN_CALENDAR,
            "start": moment.isoformat(),
            "end": (moment + timedelta(minutes=minutes)).isoformat(),
            "title": rendered.event_title,
            "alarm_minutes": 0,
        }
        parts = {"note": rendered.body}
    return Expected(channel, account, form, template, target, parts, plain)
