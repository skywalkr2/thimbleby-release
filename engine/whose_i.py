"""Whose "I" a project's evidence speaks in (S-1288 part 4).

In a message from someone else, "I" and "me" are the sender. A project the sender says they write, run or watch is
theirs, never the person's. A plain function that names the `project.add` ops of an answer whose evidence is the
sender's own first-person claim; whether the project is the person's anyway stays the person's choice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from engine.ops import OpModel, ProjectAddOp


def says_i(quote: str, first_person_words: Sequence[str]) -> bool:
    """Whether the words speak in the first person: one of the language's first-person words, whole, outside quotes."""
    outside = re.sub(r'"[^"]*"|\u201c[^\u201d]*\u201d', " ", quote)
    words = {w.strip().casefold() for w in first_person_words if w.strip()}
    return any(w.casefold() in words for w in re.findall(r"[\w']+", outside))


def senders_own(ops: Sequence[OpModel], *, from_other: bool, first_person_words: Sequence[str]) -> list[int]:
    """Indexes of the `project.add` ops that are the sender's own work, not the person's: the input came from someone
    other than the person, and the project's evidence speaks of "I" or "me", or the person is named as its
    runner, designer or watcher on the strength of such words."""
    if not from_other:
        return []
    found: list[int] = []
    for i, op in enumerate(ops):
        if not isinstance(op, ProjectAddOp) or op.evidence is None:
            continue
        if not says_i(op.evidence.quote, first_person_words):
            continue
        found.append(i)
    return found
