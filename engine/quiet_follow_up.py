"""The follow-up to someone who owes the person a promise that has gone quiet (design 6.32, 7.7): written by rules from
the wording sheet, with no AI run, for the person to send as an act (design 6.12) after their yes.

Only a promise someone else owes the person gets one; a promise the person made to someone has no chase, the person's
own update being theirs to write."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from engine import greetings, people_memory, secrets_kept, to_you
from engine.names import People


@dataclass(frozen=True)
class FollowUp:
    """A drafted follow-up: who it is for (a person id), its subject and its body, and whether a password or a code in
    the promise's words was left out of them."""

    person: str
    subject: str
    body: str
    secret_left_out: bool = False


def draft(store: Any, cfg: Any, action: str, today: date) -> FollowUp | None:
    """The follow-up for a promise that has gone quiet, or None when it hasn't, or when the person is the one who owes
    it."""
    quiet = next((q for q in people_memory.quiet_promises(store, cfg, today) if q.action == action), None)
    if quiet is None or quiet.direction != "from":
        return None
    words = cfg.language.messages
    people = People(store, cfg)
    text, gap = secrets_kept.without(to_you.item_words(store.read(), cfg, action, quiet.text), cfg, store)
    lines = [
        greetings.opening(cfg, people, quiet.person),
        "",
        words.quiet_intro,
        text,
        "",
        words.nudge_ask_one,
        "",
        words.closing,
    ]
    return FollowUp(quiet.person, words.quiet_subject.format(text=text), "\n".join(lines), gap)
