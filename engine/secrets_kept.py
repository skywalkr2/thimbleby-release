"""A password or a code stays where it was said (design 6.7).

Two rules over one finder (`engine/secret_words.py`):

- **From outside, it is never written down.** What a message, a page or a file holds of one never goes into a fact, a
  note, a to-do, a question, a summary or a lesson: the text says the message has one, and its source links to it. What
  the person types themselves is kept as typed.
- **Nobody else is told one unasked.** Words for another person hold none, wherever it came from, unless the person's
  own words for that very draft name it or give it (`engine/secret_asked.py`). What an outside message asks never
  counts, and a text the person wrote or changed is theirs. Whether a draft that holds one goes to anyone is decided
  at the yes, where each is named and ticked (`engine/act_codes.py`).

What the assistant proposes is checked here step by step (`goes_out` says which steps are words for someone else). What
the app itself puts together for someone goes through one door (`door`, `without`), which knows the values the records
hold. `tests/test_secret_doors.py` lists every step and every place that writes to someone, so a new one can't miss it.

The check (`holds-secret`) is a lint: the answer goes back once, and what still holds one then has the value left out
and the rest applied (`leave_out`). A draft that lost one says so beside it (`secret_left_out` on its record), never in
it. No message here repeats a value.
"""

from __future__ import annotations

import copy
import re
import weakref
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import unquote

from pydantic import ValidationError

from engine import key_labels, secret_asked, secret_marks
from engine.ops import ChangesetIn
from engine.secret_asked import Asked
from engine.secret_marks import Mark
from engine.secret_words import Finder, Secret, bare, finder, is_part, replaced
from engine.sides import word

CHECK = "holds-secret"
LEFT_OUT = "secret-left-out"
#: What stands where a value was in a draft: the person sees the gap, and the note beside the draft says why.
GAP = "\u2026"
#: The core's own long texts that are written for someone else: the work drafted for a to-do and the week's message.
OUTGOING_TEXTS = frozenset({("action", "work"), ("week_plan", "message")})
#: The records whose stored words a draft may have taken a value from, the person's own requests among them.
_HELD_IN = (
    "fact",
    "note",
    "action",
    "question",
    "project",
    "lesson",
    "event",
    "request",
    "glossary_entry",
    "rule",
    "series",
    "person",
    "organization",
    "week_plan",
)
#: Everything `held` reads: those, and what the person said is one or is none.
_READ = (*_HELD_IN, secret_marks.KIND)
#: Which records of a kind count. Of the requests, only the person's own: a message's holds the message's words, which
#: are checked as what they are, from outside, when it is read.
_ONLY: dict[str, dict[str, Any]] = {"request": {"origin": "pm"}}
#: The parts of a step that name things and are never prose.
_NOT_PROSE = frozenset({"op", "id", "kind", "read_version", "source", "group", "sha256", "url", "run"})
#: A day and a time are digits too, and never a value.
_DAYS = frozenset({"start", "end", "due", "at", "day", "date", "until", "proposed_start", "proposed_end"})
#: Where the link to join a meeting stands: the password in it is how everyone who is asked gets in.
JOIN = frozenset({"where", "location", "link", "links", "join"})
#: What stands between the parts of a link's address.
_ADDRESS_PARTS = re.compile(r"([/?#&=;])")
#: The fields of a to-do and a question that its reader sees.
_SHOWN = {"action": frozenset({"text", "notes"}), "question": frozenset({"title", "text"})}


def goes_out(op: Any, ctx: Any) -> bool:
    """Whether the step is, as a whole, words for another person. An act reaches others whoever it names, for a
    calendar and a folder are shared and an answer to an invitation goes to whoever sent it; only a reminder, a notice
    and a message to the person alone are theirs."""
    if op.op == "report.draft":
        return True
    if op.op == "act.draft":
        if getattr(op, "reminder", None) or getattr(op, "notice", None):
            return False
        from engine.acts import op_recipients

        to = op_recipients(op)
        return op.target.kind != "message" or not to or any(ctx.people.resolve(w).person != ctx.people.pm for w in to)
    if op.op == "question.add":
        return ctx.people.resolve(op.to).person != ctx.people.pm
    if op.op in ("text.draft", "text.propose"):
        return (op.record.kind, op.field) in OUTGOING_TEXTS
    return ctx.store.plugins.tiers.get(op.op) == "outbound" and "/" in op.op


def shared(op: Any, ctx: Any) -> bool:
    """Whether the step writes the words of a to-do or a question that is someone else's: they are told them in a
    message worded from it. The person may have typed the value in this very note for it, which is kept as typed."""

    def another(name: Any) -> bool:
        return ctx.people.resolve(name).person != ctx.people.pm

    if op.op == "action.add":
        return any(another(name) for name in op.owners)
    if op.op == "record.set" and op.field in _SHOWN.get(op.kind, ()):
        found = ctx.store.read().get(op.kind, op.id)
        if found is None:
            return False
        if op.kind == "question":
            return another(found.data["to"])
        return any(owner["person"] != ctx.people.pm for owner in found.data.get("owners") or [])
    return False


#: Every value found under the names it goes by, by its letters and digits alone.
Known = dict[str, list[Secret]]


def _add(known: Known, found: Iterable[Secret]) -> None:
    def same(secret: Secret) -> tuple[Any, ...]:
        return secret.label, secret.about, secret.shape, secret.marked and (secret.called, secret.past)

    for secret in found:
        names = known.setdefault(bare(secret.value), [])
        if not any(same(s) == same(secret) for s in names):
            names.append(secret)


@dataclass
class Look:
    """What one text is looked over with: the finder, every value known, and the ones the person said are none."""

    find: Finder
    known: Known
    none: frozenset[str] = frozenset()
    #: The values a fact states or the person marked: a mention elsewhere makes none of these the one meant now.
    stated: frozenset[str] = frozenset()

    def told(self, text: str) -> list[Secret]:
        """The values a text gives away by itself, by a word beside them or their own shape."""
        found = self.find.find(text)
        return [s for s in found if bare(s.value) not in self.none] if self.none else found

    def values(self) -> list[Secret]:
        """Each known value to look for: as the records name it, and as the person marked it."""
        found = []
        for names in self.known.values():
            found += [n for n in names if not n.marked][:1]
            seen = set()
            for name in names:
                if name.marked and (name.called, name.past) not in seen:
                    seen.add((name.called, name.past))
                    found.append(name)
        return found

    def named(self, text: str) -> list[Secret]:
        """Those, and the ones the person marked."""
        marked = [s for s in self.values() if s.marked]
        return whole([*self.told(text), *self.find.alone(text, marked)])

    def over(self, text: str, *, around: str | None = None, asked: bool = False) -> list[Secret]:
        """Each value a text holds, in order. `around` and `asked` as in `Finder.alone`."""
        return whole([*self.told(text), *self.find.alone(text, self.values(), around=around, asked=asked)])


@dataclass
class _Held:
    """The values a workspace's records hold, as of the last change to one of them, by record."""

    find: Finder
    at: int
    by_record: dict[tuple[str, str], tuple[Secret, ...]]
    #: Where in the ledger each of those records was made: what was written down last is what a name means now.
    made: dict[tuple[str, str], int]
    #: What the person said is one, or is none.
    marks: dict[str, Mark]


_HELD: weakref.WeakKeyDictionary[Any, _Held] = weakref.WeakKeyDictionary()


def held(store: Any, cfg: Any) -> Known:
    """Every value the records hold, with the names each goes by, the one written down last at the end."""
    return look(store, cfg).known


def look(store: Any, cfg: Any) -> Look:
    """What a text is looked over with now."""
    now = read(store, cfg)
    return Look(now.find, _known(store.read(), now), none_of(now.marks.values()), _stated(now))


def _stated(now: _Held) -> frozenset[str]:
    facts = (s.value for (kind, _), found in now.by_record.items() if kind == "fact" for s in found)
    return frozenset(bare(v) for v in (*facts, *(m.value for m in now.marks.values())))


def none_of(marks: Iterable[Mark]) -> frozenset[str]:
    """The values the person said are no password or code."""
    return frozenset(bare(m.value) for m in marks if not m.is_one)


def read(store: Any, cfg: Any) -> _Held:
    """The values the records hold, by record, and what the person said of them. The records are
    read once; after that only the ones written since are read again. What is read inside a save is not kept: the save
    may still be taken back, and the next one then stands at the same place in the ledger."""
    view, find = store.read(), finder(cfg)
    before = _HELD.get(store)
    if before is not None and before.find is not find:
        before = None
    written: dict[str, list[str] | None]
    if before is None:
        at, written = view.last_change_of(_READ), dict.fromkeys(_READ)  # every record there is
    else:
        at, changed = view.changed_records(before.at, _READ)
        written = dict(changed)
    marks = _marks(view, cfg, dict(before.marks) if before is not None else {}, written)
    by_record = dict(before.by_record) if before is not None else {}
    made = dict(before.made) if before is not None else {}
    for kind, ids in written.items():
        for record_id in ids or ():
            by_record.pop((kind, record_id), None)
        marked = [r[0] for r in view.project(kind, (), _ONLY.get(kind), mentioning=find.marks, among=ids)]
        for record in view.get_many(kind, marked).values() if marked else ():
            found = [
                replace(s, new=find.is_new(text, s))
                for _, text in texts(record.data)
                if find.may_hold(text)
                for s in find.find(text)
            ]
            if found:
                by_record[kind, record.id] = tuple(found)
        fresh = [r for k, r in by_record if k == kind and (k, r) not in made]
        made.update({(kind, r): int(e["seq"]) for r, e in view.first_entries(kind, fresh).items()} if fresh else {})
    if fresh := [m for m in marks if (secret_marks.KIND, m) not in made]:
        first = view.first_entries(secret_marks.KIND, fresh)
        made.update({(secret_marks.KIND, m): int(e["seq"]) for m, e in first.items()})
    now = _Held(find, at, by_record, made, marks)
    if (before is None or before.at != at) and not store.writing():
        _HELD[store] = now
    return now


def _marks(view: Any, cfg: Any, marks: dict[str, Mark], written: dict[str, list[str] | None]) -> dict[str, Mark]:
    """What the person said is one or is none, read again where that, or the record one stands in, was written."""
    if secret_marks.KIND in written and written[secret_marks.KIND] is None:
        records = view.list(secret_marks.KIND)
    else:
        again = {i for i in written.pop(secret_marks.KIND, None) or ()}
        moved = {i for kind in secret_marks.STANDS_IN for i in written.get(kind) or ()}
        again |= {m.id for m in marks.values() if m.stands_in in moved}
        records = list(view.get_many(secret_marks.KIND, again).values()) if again else []
        for mark_id in again:
            marks.pop(mark_id, None)
    written.pop(secret_marks.KIND, None)
    marker = word(cfg, "secrets.in_file")
    read = (secret_marks.of(view, record, marker) for record in records)
    return marks | {mark.id: mark for mark in read if mark is not None}


def in_order(view: Any, now: _Held) -> list[tuple[str, str]]:
    """The records that hold one, the one that says what a name means now at the end."""
    stated = _stated(now)
    newer = replaced_facts(view) if sum(kind == "fact" for kind, _ in now.by_record) > 1 else frozenset()

    def when(key: tuple[str, str]) -> tuple[bool, int]:
        """A fact that still stands says what a name means now, before anything that only mentions it. What the person
        said themselves counts as one does, unless another took its place; so does a note or a to-do that says a
        value no fact stated is the new one. A request doesn't: what it changed may have been undone."""
        if key[0] == secret_marks.KIND:
            return not now.marks[key[1]].earlier, now.made.get(key, 0)
        if key[0] not in ("fact", "request"):
            return any(s.new and bare(s.value) not in stated for s in now.by_record[key]), now.made.get(key, 0)
        return key[0] == "fact" and key[1] not in newer, now.made.get(key, 0)

    return sorted([*now.by_record, *((secret_marks.KIND, m) for m in now.marks)], key=when)


def told_in(now: _Held, key: tuple[str, str]) -> list[Secret]:
    """The values a record tells of by itself: none the person said are no such thing, and not the one a fact was only
    written down for, which is known the way the person marked it, nor a few of the words of one marked there."""
    none = none_of(now.marks.values())
    there = [m for m in now.marks.values() if m.stands_in == key[1]]
    own = {bare(m.value) for m in there if m.own_fact}
    return [
        s
        for s in now.by_record[key]
        if bare(s.value) not in none and bare(s.value) not in own and not any(is_part(s.value, m.value) for m in there)
    ]


def _known(view: Any, now: _Held) -> Known:
    known: Known = {}
    for key in in_order(view, now):
        if key[0] == secret_marks.KIND:
            mark = now.marks[key[1]]
            found = mark.secrets(now.find) if mark.is_one else []
        else:
            found = told_in(now, key)
        for secret in found:
            value = bare(secret.value)
            if not now.find.is_earlier(secret):  # "the old alarm code was 4471" makes it no newer
                known[value] = known.pop(value, [])  # the oldest first, by where each stands last
        _add(known, found)
    return known


def replaced_facts(view: Any) -> frozenset[str]:
    """The facts a newer one took the place of."""
    return frozenset(
        f.data["supersedes"] for f in view.shared_having("fact", ("supersedes",)) if f.data.get("supersedes")
    )


def found_in(store: Any, cfg: Any, text: str, around: str | None = None) -> list[Secret]:
    """Each value a text holds, whether a word marks it or a record holds it. `around` is everything it goes out with,
    where it is one of several texts."""
    return look(store, cfg).over(text, around=around, asked=True)


class Door:
    """The one way out for words the app itself puts together for someone else: each value it recognizes becomes a
    gap, whether a word marks it or a record holds it. `left_out` says whether one was, since the last look."""

    def __init__(self, store: Any, cfg: Any):
        self._store, self._cfg = store, cfg
        self._look: Look | None = None
        self._known: list[Secret] | None = None
        self.left_out = False

    def _looked_over(self) -> Look:
        if self._look is None:
            self._look = look(self._store, self._cfg)
        return self._look

    def _gaps(self, text: str, found: list[Secret]) -> str:
        self.left_out = self.left_out or bool(found)
        return replaced(text, found, GAP) if found else text

    def _without(self, text: str, *, asked: bool) -> str:
        return self._gaps(text, self._looked_over().over(text, asked=asked)) if text else text

    def __call__(self, text: str) -> str:
        return self._without(text, asked=False)

    def name(self, text: str) -> str:
        """The name of a project, a side or a link. No sentence stands around it to say what a word in it means, so a
        value the person marked is left out however it is written there, an everyday word included."""
        return self._without(text, asked=True)

    def address(self, url: str) -> str:
        """A link's address, looked at as a name is, and as it reads with its own marks ("%20") undone. The parts that
        hold none stay as they were."""
        parts = (
            self.name(plain) if "%" in part and self.name(plain := unquote(part)) != plain else part
            for part in _ADDRESS_PARTS.split(url)
        )
        found = self.name("".join(parts))
        return self.name(plain) if "%" in found and self.name(plain := unquote(found)) != plain else found

    def known(self, text: str) -> str:
        """A text for the makers of the app, whom no value is any business of: each one the records hold or the person
        marked is left out wherever and however it is written, whatever the text is about. Only a year in a day
        written in numbers stays. What merely looks like one is for the report's own mask."""
        if self._known is None:
            first = {bare(names[0].value): names[0] for names in self._looked_over().known.values() if names}
            self._known = [replace(s, marked=True, past=False) for s in first.values()]
        return self._gaps(text, whole(self._looked_over().find.alone(text, self._known, asked=True))) if text else text

    def looked(self) -> bool:
        """Whether anything was left out since this was last asked."""
        was, self.left_out = self.left_out, False
        return was


def door(store: Any, cfg: Any) -> Door:
    return Door(store, cfg)


def without(text: str, cfg: Any, store: Any) -> tuple[str, bool]:
    """One text the app puts together for someone else, with a gap for each value, and whether there was one."""
    out = door(store, cfg)
    return out(text or ""), out.left_out


@dataclass
class _Seen:
    """What one change is measured against: the person's own words, the values outside content holds, and the ones the
    workspace holds."""

    finder: Finder
    typed: str
    outside: Known
    asked: Asked
    ctx: Any
    view: Any
    look: Look
    messages: tuple[str, ...] = ()
    _all: Look | None = None

    def every(self) -> Look:
        """Every value on file, typed or from outside, read only when words for someone else are checked. What the
        person says in this very request is the newest there is: a code that no fact states yet, or one said to be the
        new one."""
        if self._all is None:
            known = {value: list(names) for value, names in self.look.known.items()}
            typed = self.look.told(self.typed)
            for found in (*self.outside.values(), typed):
                _add(known, found)
            for secret in typed:
                value = bare(secret.value)
                if self.finder.is_new(self.typed, secret) or (
                    value not in self.look.stated and not self.finder.is_earlier(secret)
                ):
                    known[value] = known.pop(value)
            self._all = Look(self.finder, known, self.look.none)
        return self._all

    def in_records(self, value: str) -> bool:
        plain = value.strip().casefold()
        return any(self.view.project(kind, (), mentioning=(plain,)) for kind in _HELD_IN if kind != "request")

    def said(self, secret: Secret) -> bool:
        """Whether the person typed this value in this very note."""
        return any(True for _ in self.finder.alone(self.typed, [secret], said=True))


def _seen(ctx: Any) -> _Seen:
    from engine.applier import _typed_words

    view, find = ctx.store.read(), finder(ctx.cfg)
    now = look(ctx.store, ctx.cfg)
    typed, _ = _typed_words(view, ctx)
    inputs = ctx.inputs
    outside = [words for _, words in inputs.parts]
    if inputs.raw_input != typed:
        outside.append(inputs.raw_input)
    if inputs.note != typed:
        outside.append(inputs.note)
    values: Known = {}
    for text in outside:
        _add(values, now.told(text))
    request = view.get("request", inputs.request) if inputs.request else None
    note, sent_back = typed, list[str]()
    if not secret_asked.started_by_person(view, request):
        note = ""
    elif request is not None:
        note, sent_back = secret_asked.turns(view, request, typed)
    return _Seen(
        find, typed, values, secret_asked.read(note, ctx.cfg, find, view, sent_back), ctx, view, now, (*outside,)
    )


def texts(value: Any, path: tuple[Any, ...] = (), *, links: bool = False) -> Iterator[tuple[tuple[Any, ...], str]]:
    """Every piece of prose in a step's or a record's fields, with where it is. `links`: the addresses too."""
    if isinstance(value, str):
        named = path and (path[-1] in _DAYS or (path[-1] in _NOT_PROSE and not (links and path[-1] == "url")))
        if value.strip() and not named:
            yield path, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from texts(inner, (*path, key), links=links)
    elif isinstance(value, (list, tuple)):
        for i, inner in enumerate(value):
            yield from texts(inner, (*path, i), links=links)


def whole(found: Iterable[Secret]) -> list[Secret]:
    kept: list[Secret] = []
    for secret in sorted(found, key=lambda s: (s.start, -s.end)):
        if not kept or secret.start >= kept[-1].end:
            kept.append(secret)
    return kept


def _kept_here(text: str, seen: _Seen) -> list[Secret]:
    """The values from outside that a text kept in the app writes down. What the message calls a key isn't one."""
    return [
        s
        for s in Look(seen.finder, seen.outside, seen.look.none).over(text)
        if not seen.said(s)
        and (bare(s.value) in seen.outside or not seen.in_records(s.value))
        and not (
            bare(s.value) not in {*seen.outside, *seen.look.known}
            and key_labels.is_name(s, seen.messages, seen.ctx.cfg)
        )
    ]


def _for_another(text: str, seen: _Seen, *, theirs: bool) -> list[Secret]:
    """The values in words another person reads that the person didn't ask for in this request. `theirs`: a to-do or a
    question of theirs, which may hold what was typed for it."""
    known, found = seen.every().known, []
    for secret in seen.every().over(text):
        # Which name it goes by is what the person asked by, so the draft's own word for it counts only when no
        # other is known.
        names = known if bare(secret.value) in known else {**known, bare(secret.value): [secret]}
        if not (theirs and seen.said(secret)) and not seen.asked.gives(secret.value, names):
            found.append(secret)
    return found


def _found(op: Any, ctx: Any, seen: _Seen) -> dict[tuple[Any, ...], tuple[str, list[Secret], bool]]:
    """Each text of a step that holds a value it must not, with the values and whether another person reads it."""
    away, theirs = goes_out(op, ctx), shared(op, ctx)
    data = op.model_dump(mode="json", exclude_none=True)
    found = {}
    for path, text in texts(data, links=away):
        evidence = path[-1] == "quote" or "evidence" in path
        out = ((away or theirs) and not evidence) or path[-1] == "reply"
        if out:
            reply = path[-1] == "reply" and not away
            secrets = _for_another(text, seen, theirs=theirs and not reply)
        else:
            secrets = _kept_here(text, seen)
        if JOIN & set(path):
            secrets = [s for s in secrets if s.shape != "link"]
        if secrets:
            found[path] = (text, secrets, out)
    return found


def _off(ctx: Any) -> bool:
    return ctx.actor == "pm" or ctx.confirmed_by_pm or ctx.actor == "engine"


def problems(cs: ChangesetIn, ctx: Any, severity: str) -> list[Any]:
    """The lint: each step, and the summary, that writes down a value it must not. The message never holds it."""
    from engine.applier import Problem

    if severity == "off" or _off(ctx):
        return []
    seen, found = _seen(ctx), []
    for i, op in enumerate(cs.ops):
        texts = _found(op, ctx, seen).values()
        if not texts:
            continue
        if any(out for *_, out in texts):
            message = "This is for someone else and holds a password, a code or an account number nobody asked to give."
            guidance = "Write it without the value. Don't say in it that something was left out."
        else:
            message = "This writes down a password, a code or an account number that came from outside."
            guidance = (
                "Never copy the value, into the evidence either: say what it is for and that the message has it, and "
                "quote other words of it."
            )
        found.append(Problem(CHECK, severity, i, message, guidance=guidance))  # type: ignore[arg-type]
    if _kept_here(cs.summary, seen):
        message = "The summary writes down a password, a code or an account number that came from outside."
        found.append(Problem(CHECK, severity, None, message, guidance="Write it without the value."))  # type: ignore[arg-type]
    return found


def _quote_without(text: str, held: list[Secret]) -> str:
    """The longest part of a quote that holds no value: the words are still the source's own."""
    pieces, at = [], 0
    for secret in held:
        pieces, at = [*pieces, text[at : secret.start]], secret.end
    return max((p.strip(" \t\n:=\"'“”-") for p in (*pieces, text[at:])), key=len) or GAP


def put(data: Any, path: tuple[Any, ...], value: str) -> None:
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


def left_out(op: int) -> Any:
    """What the change's own record says about a step that lost a value."""
    from engine.applier import Problem

    return Problem(LEFT_OUT, "warn", op, "A password, a code or an account number was left out of this.")


def leave_out(cs: ChangesetIn, ctx: Any) -> tuple[ChangesetIn, dict[int, bool]]:
    """The change with each value it must not write left out: a gap in a draft, words that say the message has it
    anywhere else, and a quote cut to its part without it. Also the steps changed, each with whether a draft for
    someone else lost one. Nothing changes when the lint is off or only warns."""
    from engine.ops import CHANGESET

    if ctx.cfg.checks.lints.get(CHECK, "off") not in ("return", "refuse", "hold") or _off(ctx):
        return cs, {}
    seen = _seen(ctx)
    note = word(ctx.cfg, "secrets.in_message")
    ops, changed = list(cs.ops), {}
    for i, op in enumerate(cs.ops):
        texts = _found(op, ctx, seen)
        if not texts:
            continue
        data = op.model_dump(mode="json", exclude_none=True)
        for path, (text, held, out) in texts.items():
            cut = _quote_without(text, held) if path[-1] == "quote" else replaced(text, held, GAP if out else note)
            put(data, path, cut)
        try:
            ops[i] = CHANGESET.validate_python({"ops": [data]}, context={"op_models": ctx.store.plugins.ops}).ops[0]
        except ValidationError:
            # The step no longer has the shape it needs. It is kept as far as it goes, and the checks refuse it: a
            # quote that is only the gap is in no source.
            said = getattr(op, "evidence", None)
            nested = {"evidence": said.model_copy(update={"quote": GAP})} if said is not None else {}
            ops[i] = op.model_copy(update={**{k: v for k, v in data.items() if isinstance(v, str)}, **nested})
        changed[i] = any(out for *_, out in texts.values())
    summary = cs.summary
    if held := _kept_here(summary, seen):
        summary = replaced(summary, held, note)
    if not changed and summary == cs.summary:
        return cs, {}
    return cs.model_copy(update={"ops": ops, "summary": summary}), changed


def masked(data: dict[str, Any], cfg: Any, seen: Look) -> dict[str, Any]:
    """The fields of a record that hold a value, each as it reads without it."""
    note, out = word(cfg, "secrets.in_message"), {}
    for name, value in data.items():
        changed = {name: copy.deepcopy(value)}
        for path, text in list(texts({name: value})):
            if held := seen.told(text):
                put(changed, path, _quote_without(text, held) if path[-1] == "quote" else replaced(text, held, note))
                out[name] = changed[name]
    return out


def note_beside(tx: Any, records: list[dict[str, Any]], w: Any) -> None:
    """Mark the drafts a step just made as having lost a value, for the note the person reads beside each."""
    for made in records:
        if made["kind"] in ("act", "action", "question", "text_version"):
            record = tx.get(made["kind"], made["id"])
            if record is not None and not record.data.get("secret_left_out"):
                tx.update(record.kind, record.id, {"secret_left_out": True}, w, read_version=record.version)


def note_released(tx: Any, outcome: dict[str, Any], records: list[dict[str, Any]], w: Any) -> None:
    """The same for a step that waited for the person and is now let in."""
    op = outcome["op"]
    draft = op.get("op") not in ("action.add", "record.set") or GAP in str(
        [op.get(f) for f in ("text", "reply", "value")]
    )
    if draft and any(p.get("check") == LEFT_OUT for p in outcome.get("problems") or []):
        note_beside(tx, records, w)


def note_on_draft(store: Any, changeset: str) -> None:
    """The same for a draft the app put together itself and filed as the person's: part of the change that made it, so
    Undo takes both back."""
    from engine.storage import WriteContext

    with store.transaction() as tx:
        cs = tx.get("changeset", changeset)
        records = cs.data["ops"][0]["records"]
        note_beside(tx, records, WriteContext("pm", "trusted", "act.draft#0", changeset, cs.data["request"]))


def label(text: str | None, ctx: Any) -> str | None:
    """The line that names a step of the app's own upkeep, which may set aside a record that holds a value."""
    if not text or ctx.actor != "engine":
        return text
    return replaced(text, look(ctx.store, ctx.cfg).named(text), GAP)
