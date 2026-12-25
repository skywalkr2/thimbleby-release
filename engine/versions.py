"""Versions of one document in a watched folder (design 6.2, "Versions of one document").

Files whose names differ only by version marks (v3, v3_1, v2.0) and the configured words (FOR REVIEW, DRAFT, FINAL) are
one family within the same top folder; an archive folder doesn't make a new family. Files of one name with different
dates (2026-10-21, 20261021) and no version mark are each their own document, whatever words they carry: the names can't
tell a document's drafts from the minutes of other weeks. When a finished one follows one that isn't, the assistant is
told that the earlier may be its draft (`Families.drafts_before`, `Families.final_after`) and judges. The
current copy is the highest version, then the latest date in the name, among the family's files outside an archive
folder. Copies are compared only by the version or date both carry: a copy is current only when it outranks every other
one that way. When the marks tie, only one copy carries a mark, or one says a copy is newer and the other says another
is, nothing is closed as older and the person is asked once (never again once set aside). The modified time never
orders copies, because a sync, a restore or a copy changes it. A bare number of three or more digits is an id, never a
version, so two documents that differ only by an id stay apart.

The person's own choices (design 6.2) are read from the settings: files said to be one document join their families
(`same_document`), a file said not to belong to its name's family stands alone (`not_same`), and a copy said to be the
current one is (`current`). Each choice names a file by its content (the hash of its text), so it survives the older
copy moving into an archive folder and the current copy being renamed; an entry written as a path (an earlier version
of the app, or a file no longer listed) still names the file at that path. Nothing here writes or reads a file: it
works on the keys (paths), hashes and modified times a read gave.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import PurePosixPath
from typing import Any

#: Connectors whose item keys are paths in a folder, so their files can be families.
FOLDER_CONNECTORS = frozenset({"folder"})

_DATE = re.compile(r"(?<!\d)(\d{4})([-_.]?)(\d{2})\2(\d{2})(?!\d)")
_VERSION = re.compile(r"(?<![a-z0-9])v(\d+(?:[._]\d+)*)(?![a-z0-9])", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\s_\-.]+")

#: How many earlier files a finished one names as its possible drafts.
DRAFTS_NAMED = 3


def digest_of(text: str) -> str:
    """The hash a file's text is known by: the one the watcher keeps on its snapshot (`content_hash`)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: The hash of no text: what a document, spreadsheet, presentation or PDF has before its file is read. It names no file.
EMPTY_DIGEST = digest_of("")


def shared_digests(digests: Iterable[str]) -> set[str]:
    """The hashes that can't name one file: the hash of no text, and any more than one file has."""
    seen: set[str] = set()
    shared = {EMPTY_DIGEST}
    for d in digests:
        if d in seen:
            shared.add(d)
        seen.add(d)
    return shared


def edits_followed(found: Iterable[Listed], before: Mapping[str, str]) -> dict[str, str]:
    """For each listed file whose text changed since the last read (`before`: its key to the hash it had then), the old
    hash to the new one, so a choice that named the old text still names the file. A hash more than one file has, then
    or now, or the hash of no text, is never followed from or to: it would name every such file."""
    found = list(found)
    now_shared = shared_digests(i.digest for i in found)
    then_shared = shared_digests(before.values())
    return {
        before[i.key]: i.digest
        for i in found
        if i.key in before
        and before[i.key] != i.digest
        and before[i.key] not in then_shared
        and i.digest not in now_shared
    }


@dataclass(frozen=True)
class Listed:
    """A file a read found, for the families: its key (path), when it changed and the hash of its text."""

    key: str
    changed_at: str | None
    digest: str


@dataclass(frozen=True)
class Copy:
    """One file: its key (path inside the watched folder), family, rank marks (version, date, modified time; the last is
    never ranked), whether it sits in an archive, and the hash of its text (empty when not known)."""

    key: str
    title: str
    family: tuple[str, str]
    archived: bool
    rank: tuple[tuple[int, ...], str, str]
    digest: str = ""
    words: tuple[str, ...] = ()  # the configured words its name carries, in lower case

    def named_in(self, names: Collection[str]) -> bool:
        """Whether a choice names this file: by its content, or (an older entry) by its path."""
        return self.key in names or bool(self.digest and self.digest in names)


def _valid_date(match: re.Match[str]) -> str | None:
    year, month, day = int(match[1]), int(match[3]), int(match[4])
    try:
        return date(year, month, day).isoformat() if 1900 <= year <= 2200 else None
    except ValueError:
        return None


def marks_of(stem: str, ignore: Iterable[str] = ()) -> tuple[str, str, tuple[int, ...]]:
    """(the name with the marks taken out, the date or "", the version): `Deck_v3_1` gives ("deck", "", (3, 1))."""
    name, found_date, version, _ = _marks(stem, ignore)
    return name, found_date, version


def _marks(stem: str, ignore: Iterable[str] = ()) -> tuple[str, str, tuple[int, ...], tuple[str, ...]]:
    """`marks_of`, and the configured words that were taken out (in lower case, sorted)."""
    found_date = ""
    words: set[str] = set()

    def take_date(match: re.Match[str]) -> str:
        nonlocal found_date
        valid = _valid_date(match)
        if valid is None:
            return match[0]
        found_date = max(found_date, valid)
        return " "

    text = _DATE.sub(take_date, stem)
    versions = [tuple(int(n) for n in re.split(r"[._]", m[1])) for m in _VERSION.finditer(text)]
    text = _VERSION.sub(" ", text)
    for word in sorted((w for w in ignore if w.strip()), key=len, reverse=True):
        pattern = (
            r"(?<![a-z0-9])" + r"[\s_\-.]+".join(re.escape(p) for p in re.split(r"\s+", word.strip())) + r"(?![a-z0-9])"
        )
        text, taken = re.subn(pattern, " ", text, flags=re.IGNORECASE)
        if taken:
            words.add(" ".join(word.split()).casefold())
    name = _SEPARATORS.sub(" ", text).strip().casefold()
    return name, found_date, max(versions, default=()), tuple(sorted(words))


def folder_of(key: str, archives: Iterable[str]) -> str:
    """The folder a file sits in inside the watched folder, with archive folders left out: files side by side, or an
    older copy moved into an archive beside them, share it."""
    archive_names = {a.casefold() for a in archives}
    folders = [p for p in PurePosixPath(key).parent.parts if p not in ("", ".")]
    return "/".join(p for p in folders if p.casefold() not in archive_names)


def copy_of(key: str, modified: str | None, ignore: Iterable[str], archives: Iterable[str], digest: str = "") -> Copy:
    """Read a file's key into its family and rank. A family is the files of one folder whose names differ only by their
    marks; a name whose only mark is a date is one of a series (weekly minutes, monthly statements), each its own
    document. A name with a date and one of the configured words is a version of one document here; `in_series` makes
    it a document of its date when the files side by side have other dates."""
    path = PurePosixPath(key)
    archive_names = {a.casefold() for a in archives}
    archived = any(p.casefold() in archive_names for p in path.parent.parts if p not in ("", "."))
    name, stamp, version, words = _marks(path.stem, ignore)
    name = name or path.stem.casefold()
    if stamp and not version and not words:
        name = f"{name} {stamp}"
    family = (folder_of(key, archives).casefold(), name)
    return Copy(key, path.name, family, archived, (version, stamp, modified or ""), digest, words)


def _dated(copy: Copy) -> bool:
    """Whether a file's name carries a date and one of the configured words, and no version."""
    return bool(copy.rank[1] and not copy.rank[0] and copy.words)


def _of_its_date(copy: Copy) -> Copy:
    return replace(copy, family=(copy.family[0], f"{copy.family[1]} {copy.rank[1]}"))


def _dates_of(copies: Iterable[Copy]) -> dict[tuple[str, str], set[str]]:
    """The dates the dated, worded files of each name have."""
    dates: dict[tuple[str, str], set[str]] = {}
    for c in copies:
        if _dated(c):
            dates.setdefault(c.family, set()).add(c.rank[1])
    return dates


def in_series(copies: Iterable[Copy]) -> list[Copy]:
    """The copies, with the dated files of one name that have more than one date each made a document of its date, as
    dated files with no word are: weekly minutes are each read, whether they say DRAFT or FINAL. Files of one date stay
    versions of one document, and so does a name with only one date beside a file that has none."""
    copies = list(copies)
    dates = _dates_of(copies)
    return [_of_its_date(c) if _dated(c) and len(dates[c.family]) > 1 else c for c in copies]


@dataclass(frozen=True)
class Decision:
    """Which copy of a family is current. `current` is None when the family has no copy outside an archive folder, or
    when the copies can't be told apart (`unclear`, with why in `why`: "tie" or "disagree")."""

    current: Copy | None
    unclear: tuple[Copy, ...] = ()
    why: str = ""


def _order(a: Copy, b: Copy) -> str:
    """How two copies compare by the marks both carry: "a" or "b" when one is newer, "tie" when the marks they share
    are equal or they share none, "disagree" when the version says one is newer and the date says the other is.
    A mark only one of them carries is not compared, and the modified time is never read."""
    by_version = by_date = 0
    if a.rank[0] and b.rank[0] and a.rank[0] != b.rank[0]:
        by_version = 1 if a.rank[0] > b.rank[0] else -1
    if a.rank[1] and b.rank[1] and a.rank[1] != b.rank[1]:
        by_date = 1 if a.rank[1] > b.rank[1] else -1
    if by_version and by_date and by_version != by_date:
        return "disagree"
    decided = by_version or by_date
    return "a" if decided > 0 else "b" if decided < 0 else "tie"


def outranks(newer: Copy, other: Copy) -> bool:
    """Whether the marks both carry say `newer` is the later copy of the two."""
    return _order(newer, other) == "a"


def decide(copies: Iterable[Copy], pinned: Collection[str] = ()) -> Decision:
    """The current copy of a family: a copy the person named, else the one copy that outranks every other eligible
    copy by the version or date both carry. Anything else (a tie, a mark only one copy carries, a version and a date
    that disagree) leaves it unclear, with every copy no other outranks in question. The modified time never orders
    copies."""
    live = [c for c in copies if not c.archived]
    if not live:
        return Decision(None)
    named = [c for c in live if c.named_in(pinned)]
    if named:
        return Decision(max(named, key=lambda c: (c.rank[:2], c.key)))
    if len(live) == 1:
        return Decision(live[0])
    for c in live:
        if all(outranks(c, o) for o in live if o.key != c.key):
            return Decision(c)
    open_ = [c for c in live if not any(outranks(o, c) for o in live if o.key != c.key)] or live
    disagree = any(_order(a, b) == "disagree" for a in open_ for b in open_ if a.key < b.key)
    return Decision(None, tuple(sorted(open_, key=lambda c: c.key)), "disagree" if disagree else "tie")


def current_of(copies: Iterable[Copy]) -> Copy | None:
    """The current copy when the versions and dates tell, else None."""
    return decide(copies).current


def replaced_by(copies: Iterable[Copy], current: Copy) -> Copy | None:
    """The copy the current one replaces: the best-marked other copy of the family, one outside an archive first."""
    others = [c for c in copies if c.key != current.key]
    return max(others, key=lambda c: (not c.archived, c.rank[:2], c.key)) if others else None


def family_id(family: tuple[str, str]) -> str:
    """A family as one string, to name it in a question."""
    return "|".join(family)


@dataclass(frozen=True)
class Choices:
    """What the person said by hand about one watched folder's files."""

    same: tuple[tuple[str, ...], ...] = ()
    apart: frozenset[str] = frozenset()
    current: frozenset[str] = frozenset()


def choices_of(settings: Any, source: str | None, followed: Mapping[str, str] | None = None) -> Choices:
    """The person's choices for one watched folder, from `watch.versions`. `followed` maps the hash a choice names to
    the hash the file has now, for a file edited in place since the choice was made, so the choice still names it."""
    if source is None:
        return Choices()
    now = followed or {}
    return Choices(
        same=tuple(
            tuple(now.get(f, f) for f in link.files)
            for link in settings.same_document
            if link.source == source and link.files
        ),
        apart=frozenset(now.get(f, f) for f in settings.not_same.get(source, ())),
        current=frozenset(now.get(f, f) for f in settings.current.get(source, ())),
    )


def _own(item: Any, shared: Collection[str]) -> str:
    digest = getattr(item, "digest", "") or ""
    return "" if digest in shared else digest


class Families:
    """The files a read found, grouped into families. `source` names the watched folder, so the person's choices for
    it apply. A family the marks can't decide stays unclear whether or not anyone can be asked. Each item has a `key`,
    a `changed_at` and, when known, a `digest` (the hash of its text); `followed` maps the hash a choice names to the
    file's hash now."""

    def __init__(
        self,
        items: Iterable[Any],
        settings: Any,
        source: str | None = None,
        *,
        followed: Mapping[str, str] | None = None,
    ) -> None:
        self._settings = settings
        self.choices = choices_of(settings, source, followed)
        items = list(items)
        # A hash more than one file has (or the hash of no text) names none of them: a choice reaches it only by path.
        shared = shared_digests(getattr(i, "digest", "") or "" for i in items)
        named = [
            copy_of(i.key, i.changed_at, settings.ignore_words, settings.archive_folders, _own(i, shared))
            for i in items
        ]
        self._dates = _dates_of(named)
        self._finished = {" ".join(w.split()).casefold() for w in settings.final_words}
        self._of_name: dict[tuple[str, str], list[Copy]] = {}  # the dated, worded files of each name
        for c in named:
            if _dated(c) and not c.named_in(self.choices.apart):
                self._of_name.setdefault(c.family, []).append(c)
        self._name_of = {c.key: name for name, group in self._of_name.items() for c in group}
        raw = in_series(named)
        self._named = {n: c for c in raw for n in (c.key, c.digest) if n}
        self._joined = self._join()
        self.copies = [self._place(c) for c in raw]
        self.by_key = {c.key: c for c in self.copies}

    def _join(self) -> dict[tuple[str, str], tuple[str, str]]:
        """The family each name's family joins, from the files the person said are one document."""
        parent: dict[tuple[str, str], tuple[str, str]] = {}

        def find(x: tuple[str, str]) -> tuple[str, str]:
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for group in self.choices.same:
            names = [self._node(c) for c in (self._named_copy(k) for k in group) if c is not None]
            for other in names[1:]:
                a, b = find(names[0]), find(other)
                if a != b:
                    parent[max(a, b)] = min(a, b)
        return {x: find(x) for x in list(parent)}

    def _named_copy(self, name: str) -> Copy | None:
        """The file a choice's entry names: the one with that hash or path in this read; an entry that is a path no file
        has now still names the family its path would have; a hash no file has now names none."""
        found = self._named.get(name)
        if found is not None:
            return found
        if re.fullmatch(r"[0-9a-f]{64}", name):
            return None
        return copy_of(name, None, self._settings.ignore_words, self._settings.archive_folders)

    def _node(self, copy: Copy) -> tuple[str, str]:
        """What a file joins others as: the family its name puts it in, or, for a file the person split off, itself."""
        return ("", "apart " + (copy.digest or copy.key)) if copy.named_in(self.choices.apart) else copy.family

    def _place(self, copy: Copy) -> Copy:
        """The copy in the family the person's choices put it in."""
        node = self._node(copy)
        return replace(copy, family=self._joined.get(node, node))

    def _copy(self, key: str, modified: str | None = None) -> Copy:
        """The file's copy; one that is gone is placed as it would be beside the files that are there."""
        if (found := self.by_key.get(key)) is not None:
            return found
        copy = copy_of(key, modified, self._settings.ignore_words, self._settings.archive_folders)
        if _dated(copy) and self._dates.get(copy.family, set()) - {copy.rank[1]}:
            copy = _of_its_date(copy)
        return self._place(copy)

    def family(self, key: str, modified: str | None = None) -> list[Copy]:
        mine = self._copy(key, modified)
        return [c for c in self.copies if c.family == mine.family]

    def decision(self, key: str, modified: str | None = None) -> Decision:
        """Which copy of the file's family is current, or why that can't be told."""
        return decide(self.family(key, modified), self.choices.current)

    def unclear(self, key: str) -> tuple[str, tuple[Copy, ...], str] | None:
        """For a file whose family's current copy can't be told: (the family's id, the copies in question, why)."""
        mine = self._copy(key)
        found = self.decision(key)
        return (family_id(mine.family), found.unclear, found.why) if found.unclear else None

    def older_than_current(self, key: str, modified: str | None = None, gone: bool = False) -> str | None:
        """Why this file's change closes itself, or None when it is the current copy, when the family's current copy
        can't be told (nothing closes unasked), or when the family has none and the file isn't in an archive folder."""
        mine = self._copy(key, modified)
        found = self.decision(key, modified)
        current = found.current
        if current is not None and current.key != key and (not gone or outranks(current, mine)):
            return f"an older version; the current one is {current.title}"
        if current is None and mine.archived and not gone:
            return "an older version, kept in an archive folder"
        return None

    def replaces(self, key: str) -> str | None:
        """For the current copy: the title of the version it replaces, if the family has another."""
        family = self.family(key)
        current = self.decision(key).current
        if current is None or current.key != key:
            return None
        older = replaced_by(family, current)
        return older.title if older else None

    def _is_finished(self, copy: Copy) -> bool:
        """Whether every word its name carries says the document is finished ("FINAL DRAFT" is a draft)."""
        return set(copy.words) <= self._finished

    def _others(self, key: str) -> tuple[Copy | None, list[Copy]]:
        """A dated, worded file, and those of its name with another date that aren't one document with it (the person
        can say they are)."""
        group = self._of_name.get(self._name_of.get(key, ("", "")), [])
        mine = next((c for c in group if c.key == key), None)
        if mine is None:
            return None, []
        family = self.by_key[key].family
        return mine, [c for c in group if c.rank[1] != mine.rank[1] and self.by_key[c.key].family != family]

    def drafts_before(self, key: str) -> list[str]:
        """For a finished file: the titles of the earlier files of its name that may be its drafts, the latest first, at
        most `DRAFTS_NAMED`: those not finished, dated after the finished one before it."""
        mine, others = self._others(key)
        if mine is None or not self._is_finished(mine):
            return []
        earlier = [c for c in others if c.rank[1] < mine.rank[1]]
        since = max((c.rank[1] for c in earlier if self._is_finished(c)), default="")
        drafts = [c for c in earlier if c.rank[1] > since]
        return [c.title for c in sorted(drafts, key=lambda c: (c.rank[1], c.key), reverse=True)[:DRAFTS_NAMED]]

    def final_after(self, key: str) -> str | None:
        """For a file that isn't finished: the title of the finished file of its name that comes next, unless one of
        its own date is finished."""
        mine, others = self._others(key)
        if mine is None or self._is_finished(mine):
            return None
        if any(c.rank[1] == mine.rank[1] and self._is_finished(c) for c in self._of_name[self._name_of[key]]):
            return None
        later = [c for c in others if c.rank[1] > mine.rank[1] and self._is_finished(c)]
        return min(later, key=lambda c: (c.rank[1], c.key)).title if later else None
