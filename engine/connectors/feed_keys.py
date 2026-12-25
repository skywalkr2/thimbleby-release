"""What each entry of a feed is known by (design 6.4, "Watchers"), so an entry is read once however its feed is made.

An entry is known by its own id, else by its link, else by its words. An id or a link that only one entry has is the key
as it is. One that several entries have is shared: each of them is told apart by a short mark of the next thing the
entry has (its link, its title, its text), never of its date, since many feeds stamp their entries with the time they
were asked. The feed's state remembers which ids and links are shared, and which entry already had one to itself when
another came with it, so no key moves when an entry arrives or drops off, the oldest included.

Entries saved under the keys an earlier version gave them (a mark of the date after the link) are found again by their
words, so they are not read a second time (`with_saved_keys`)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from engine.connectors import Poll, SourceItem
from engine.html_text import as_text

#: How much of the hash tells two entries apart in a key. An earlier version's marks were shorter (`_OLD_MARK`), so a
#: key says which version made it.
_MARK = 12
_OLD_MARK = 10
#: How much of the hash the state keeps of a key and of an entry's title and text.
_KEPT = 10
#: The most shared ids and links remembered after no entry listed has them.
_REMEMBERED = 200
#: What follows an id or a link in a key: an earlier version's mark, or this one's marks, then a number for twins.
_SUFFIX = re.compile(rf"(?:#[0-9a-f]{{{_OLD_MARK}}}|(?:#[0-9a-f]{{{_MARK}}})+)?(?:#\d{{1,3}})?$")


def _hash(text: str, length: int = _KEPT) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


@dataclass(frozen=True)
class FeedItem(SourceItem):
    """A feed's entry with what its key was made from: the id, link or address it is known by (`base`), whether other
    entries have that too (`shared`), and the key an earlier version gave it (`old_key`)."""

    base: str = ""
    shared: bool = False
    old_key: str = ""


@dataclass
class Entry:
    """One entry as the feed gives it. `own_id` and `link` as written, `title` its own (empty when it has none),
    `published` when it says it was first published, which only an earlier version's key was made from."""

    item: SourceItem
    own_id: str = ""
    link: str = ""
    title: str = ""
    published: str | None = None
    parts: list[str] = field(default_factory=list)

    def marks(self) -> tuple[str, str]:
        return _hash(self.title), _hash(self.item.text)


class _Memory:
    """What the feed's state keeps between reads: for an id, a link or a longer key, whether several entries had it,
    and the title and text of the entry that has it to itself."""

    def __init__(self, state: Mapping[str, Any]) -> None:
        self.before = {k[0]: k for k in state.get("keys") or [] if isinstance(k, list) and len(k) == 4}
        self.now: dict[str, list[Any]] = {}

    def _of(self, key: str) -> list[Any]:
        return self.now.get(key) or self.before.get(key) or [key, 0, "", ""]

    def known(self, key: str) -> bool:
        return _hash(key) in self.before

    def shared(self, key: str) -> bool:
        return bool(self._of(_hash(key))[1])

    def share(self, key: str) -> None:
        kept = self._of(_hash(key))
        self.now[kept[0]] = [kept[0], 1, *kept[2:]]

    def hold(self, key: str, entry: Entry) -> None:
        kept = self._of(_hash(key))
        self.now[kept[0]] = [kept[0], kept[1], *entry.marks()]

    def held(self, key: str) -> tuple[str, str] | None:
        kept = self._of(_hash(key))
        return (kept[2], kept[3]) if kept[2] else None

    def state(self) -> list[list[Any]]:
        gone = [k for key, k in self.before.items() if key not in self.now and k[1]]
        return [*gone[-_REMEMBERED:], *self.now.values()]


def _holder(memory: _Memory, base: str, group: list[Entry]) -> Entry | None:
    """The entry of the group that already has the plain key: the one that says what it said, else the one with its
    title or its text, unless that one is known by a longer key already. When one entry had it and all of them say
    something else now, the oldest is taken for it."""
    held = memory.held(base)
    if held is None:
        return None
    same = next((e for e in group if e.marks() == held), None)
    if same is not None:
        return same
    free = [e for e in group if not (e.parts and memory.known(_longer(base, e)))]
    for n in (0, 1):
        for entry in free:
            if entry.marks()[n] == held[n]:
                return entry
    return free[0] if free and not memory.shared(base) else None


def _longer(base: str, entry: Entry) -> str:
    return f"{base}#{_hash(entry.parts[0], _MARK)}"


def _place(memory: _Memory, base: str, group: list[Entry], keys: dict[int, str], always: bool = False) -> None:
    """Give each entry of the group (oldest first), which all have `base`, its key."""
    if len(group) == 1 and not always and not memory.shared(base):
        keys[id(group[0])] = base
        memory.hold(base, group[0])
        return
    holder = None if always else _holder(memory, base, group)
    if holder is not None:
        keys[id(holder)] = base
        memory.hold(base, holder)
    rest = [e for e in group if e is not holder]
    if not always:
        memory.share(base)
    longer: dict[str, list[Entry]] = {}
    for entry in rest:
        if entry.parts:
            longer.setdefault(_longer(base, entry), []).append(entry)
    # Entries alike in everything are numbered from the oldest.
    for number, entry in enumerate((e for e in rest if not e.parts), 1 if holder is None else 2):
        keys[id(entry)] = base if number == 1 else f"{base}#{number}"
    for key, entries in longer.items():
        for entry in entries:
            entry.parts = entry.parts[1:]
        _place(memory, key, entries, keys)


def _old_keys(entries: Sequence[Entry], address: str) -> dict[int, str]:
    """The key an earlier version gave each entry listed now: its id, or its link with a mark of its date."""
    given: dict[int, str] = {}
    seen: set[str] = set()
    for entry in reversed(entries):
        base = entry.own_id or entry.link or address
        marked = f"{base}#{_hash(entry.published or entry.item.title, _OLD_MARK)}"
        key = base if entry.own_id and base not in seen else marked
        number, plain = 1, key
        while key in seen:
            number += 1
            key = f"{plain}#{number}"
        seen.add(key)
        given[id(entry)] = key
    return given


def keyed(entries: Sequence[Entry], state: Mapping[str, Any], address: str) -> tuple[list[SourceItem], dict[str, Any]]:
    """The entries (as the feed lists them, newest first) with the key of each, and the state to keep for the next
    read."""
    memory = _Memory(state)
    groups: dict[tuple[str, bool], list[Entry]] = {}
    for entry in reversed(entries):
        own = [p for p in (entry.own_id, entry.link) if p]
        words = [p for p in (entry.title, entry.item.text) if p]
        entry.parts = list(dict.fromkeys([*own[1:], *words])) if own else ["\n".join(words)]
        groups.setdefault((own[0] if own else address, not own), []).append(entry)
    keys: dict[int, str] = {}
    for (base, by_words), group in groups.items():
        _place(memory, base, group, keys, always=by_words)
    old = _old_keys(entries, address)
    items: list[SourceItem] = []
    taken: set[str] = set()
    for entry in entries:
        base = entry.own_id or entry.link or address
        key, number = keys[id(entry)], 1
        while key in taken:  # an id or a link that reads like another entry's longer key
            number += 1
            key = f"{keys[id(entry)]}#{number}"
        taken.add(key)
        shared = key != base or memory.shared(base)
        values = {k: getattr(entry.item, k) for k in SourceItem.__dataclass_fields__}
        items.append(FeedItem(**{**values, "key": key}, base=base, shared=shared, old_key=old[id(entry)]))
    return items, {**state, "keys": memory.state()}


def with_saved_keys(poll: Poll, seen: Mapping[str, Any]) -> Poll:
    """The read with each entry that is saved under another key than its own given that key, so it is compared with what
    was saved and not read as a new one: an earlier version's keys had a mark of the date in them. An entry is the
    saved one that says the same, else the one saved under the key that version gives it, else, for a link only it
    has, the one last saved for that link. `seen` are the saved items by key; each stands for one entry."""
    listed = {i.key for i in poll.items}
    strangers = [i for i in poll.items if isinstance(i, FeedItem) and i.key not in seen]
    if not strangers:
        return poll
    bases = {i.base for i in strangers}
    free: dict[str, dict[str, Any]] = {}
    for key, snapshot in seen.items():
        base = _SUFFIX.sub("", key)
        if base in bases and key not in listed:
            free.setdefault(base, {})[key] = snapshot
    chosen: dict[str, str] = {}

    def give(item: FeedItem, key: str) -> None:
        chosen[item.key] = key
        del free[item.base][key]

    left = [i for i in strangers if free.get(i.base)]
    for item in left:
        digest = hashlib.sha256(as_text(item.text).encode("utf-8")).hexdigest()
        for key, snapshot in free[item.base].items():
            if snapshot.data["content_hash"] == digest and snapshot.data["title"] == item.title:
                give(item, key)
                break
    for item in left:
        if item.key not in chosen and item.old_key in free[item.base]:
            give(item, item.old_key)
    for item in left:
        if item.key not in chosen and not item.shared and free[item.base]:
            give(item, max(free[item.base], key=lambda k: str(free[item.base][k].data["seen_at"])))
    if not chosen:
        return poll
    return replace(poll, items=[replace(i, key=chosen.get(i.key, i.key)) for i in poll.items])
