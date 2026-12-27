"""Where the words an answer rests on stand (design 6.25): the record whose line holds them, else the user guide or the
settings. The app works it out from what the answer was given, never from what the answer says about itself, and words
that stand in several records alike have no place."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from engine.id_words import ID, whole_title
from engine.quoted_words import normalize, proves

#: What the parts of an ask's material are called: lines that each start with the id of their record, the lines of the
#: one record the conversation is about (the id follows the colon), and the two that hold no record.
RECORDS, ONE_RECORD, GUIDE, SETTINGS = "records", "record:", "guide", "settings"


def _records(quote: str, places: Iterable[tuple[str, str]], plain: Collection[str]) -> list[str]:
    """The ids of the records whose own line holds the quote, each once."""
    found: list[str] = []
    for place, words in places:
        if place != RECORDS and not place.startswith(ONE_RECORD):
            continue
        for line in words.splitlines():
            if not proves(quote, line, plain):
                continue
            first = ID.search(line)
            record_id = place.removeprefix(ONE_RECORD) if place != RECORDS else first.group(1) if first else ""
            if record_id and record_id not in found:
                found.append(record_id)
    return found


def place_of(
    quote: str, places: Iterable[tuple[str, str]], view: Any, by_prefix: Mapping[str, str], plain: Collection[str]
) -> dict[str, Any]:
    """The `record` (its kind and id) or the `place` a quote stands in, as an answer's cite keeps it; empty when it
    isn't known. Of several records whose line holds the words, the one titled exactly so, else the only one whose title
    has them: a to-do's own words count before the name of its project beside them."""
    places = list(places)
    stored = []
    for record_id in _records(quote, places, plain):
        kind = by_prefix.get(record_id.rsplit("-", 1)[0])
        record = view.get(kind, record_id) if kind else None
        if record is not None:
            stored.append((kind, record_id, whole_title(record.data) or ""))
    if len(stored) > 1:
        stored = (
            [s for s in stored if normalize(s[2]) == normalize(quote)]
            or [s for s in stored if proves(quote, s[2], plain)]
        )  # fmt: skip
    if len(stored) == 1:
        return {"record": {"kind": stored[0][0], "id": stored[0][1]}}
    if stored:
        return {}
    for place in (SETTINGS, GUIDE):
        if any(name == place and proves(quote, words, plain) for name, words in places):
            return {"place": place}
    return {}
