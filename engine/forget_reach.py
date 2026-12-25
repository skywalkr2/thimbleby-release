"""What else holds a forgotten person (design 5.2, 12.4; S-0443 part 2), reached by the same `person.forget` change.

Four rules decide what happens to each thing that holds them:

- **R1, content from them:** the mail they sent (its snapshot, saved source records, saved text files and the requests
  made from it), the answers they gave, and the files kept from their mail. The content goes as a confirmed set-aside's
  deletion does (`engine/set_aside.py`, `engine/files.py`): a marker in its place, the text files and bytes gone unless
  something else still holds them, the ledger's earlier values given up. The knowledge log of the runs made from their
  mail goes too.
- **R2, records that exist only for them:** routing entries and style notes about them and standing yeses for them. They
  are blanked and removed.
- **R3, the person's own work that mentions them:** every other record. It stays, references by id stay, and any copy of
  their name, address or phone in its words is replaced by a marker. An evidence quote taken from their mail is replaced
  by a "quote forgotten" marker. The long texts of such records are rewritten the same way.
- **R4, outside the database:** the private evaluation cases built from their mail or naming them are removed.

Every record changed is listed in the registry (`engine/redactions.py`) under `person.forget`, so the synced folder's
comparison and Undo cover it. Only the core's own record kinds are reached; a plugin's records are not.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.people_forget import FORGOTTEN_NAME
from engine.state_file import write_whole
from engine.storage import StoreError, quiet_reads
from engine.storage.store import FORGOTTEN_QUOTE

#: What takes the place of a copy of an address, a phone number, an evidence quote, a piece of content and an answer.
FORGOTTEN_ADDRESS = "forgotten address"
FORGOTTEN_NUMBER = "forgotten number"
FORGOTTEN_CONTENT = "Forgotten with the person"
FORGOTTEN_ANSWER = "Answer forgotten"
#: The request states a forgotten mail's unfinished request is closed from.
_UNFINISHED = ("queued", "needs_you", "failed")
_SEPARATORS = r"[\s().\-]*"
#: The ledger entry (on the forgotten person's record) that lists what the forget gave up: a list of
#: [kind, record id, field] with ids and field names only. The synced folder's comparison and Undo read it.
REACH_FIELD = "forgotten_reach"
#: The two listed "fields" that are not a record's field: the evidence quotes of a record's entries, and (on a source)
#: every entry anywhere whose evidence quotes it.
EVIDENCE_QUOTE = "evidence quote"
QUOTED_FROM = "quoted from"


def _loose(text: str) -> str:
    """A pattern for a text in which any run of spaces matches any spacing."""
    return r"\s+".join(re.escape(part) for part in text.split())


class Identifiers:
    """What names a person: their names, their addresses and their phone numbers. `say` replaces each in a text with its
    marker, whatever the case or spacing; `found` says whether a text holds any.

    The full name of two or more words, the addresses and the numbers name only them, so they are replaced wherever
    they are. A full name of one word is a first name. A first name or an alias matches only with a capital first
    letter. One that nobody else has and that no record not about them holds (`widen`) is replaced wherever it is too;
    one shared with another person, used as an ordinary word ("bill") or written in a record not about them ("Send the
    invoice by April 30") is replaced only when asked (`weak=True`), for a record that refers to the person by id or
    also holds one of the others, or wherever it is when the person ticked it."""

    def __init__(self, data: dict[str, Any]) -> None:
        from engine.contacts import all_values

        full = " ".join(str(data.get("full_name") or "").split())
        self.full = full if len(full) > 1 and len(full.split()) > 1 else ""
        one_word = [full] if len(full) > 1 and not self.full else []
        aliases = {" ".join(str(n).split()) for n in (data.get("aliases") or []) if n}
        first = " ".join(str(data.get("first_name") or "").split())
        self.short = sorted(
            {n for n in (*aliases, first, *one_word) if len(n) > 1 and n.casefold() != self.full.casefold()},
            key=lambda n: (-len(n), n),
        )
        self.people = [self.full] if self.full else []
        self.names = sorted({*self.people, *self.short}, key=lambda n: (-len(n), n))
        values = sorted({v for v in all_values(data.get("how_to_reach")) if v}, key=lambda v: (-len(v), v))
        self._strong: list[tuple[re.Pattern[str], str]] = []
        self._weak: list[tuple[re.Pattern[str], str]] = []
        self._address: list[re.Pattern[str]] = []
        self._full_rule: re.Pattern[str] | None = None
        for value in values:
            digits = re.sub(r"\D", "", value)
            if "@" not in value and len(digits) >= 6 and len(digits) * 2 >= len(re.sub(r"\s", "", value)):
                # The number as written, and without its country code (the last ten digits), as people write it.
                for part in dict.fromkeys([digits, digits[-10:]]):
                    pattern = r"(?<!\d)(?:[+(]\s*)?" + _SEPARATORS.join(part) + r"(?!\d)"
                    self._strong.append((re.compile(pattern), FORGOTTEN_NUMBER))
                continue
            pattern = r"(?<![\w.+%-])" + _loose(value) + r"(?![\w-])"
            rule = re.compile(pattern, re.IGNORECASE)
            self._strong.append((rule, FORGOTTEN_ADDRESS))
            if "@" in value:
                self._address.append(rule)
        if self.full:
            rule = re.compile(r"(?<!\w)" + _loose(self.full) + r"(?!\w)", re.IGNORECASE)
            self._strong.append((rule, FORGOTTEN_NAME))
            self._full_rule = rule
        self._wide: list[tuple[re.Pattern[str], str]] = []
        self.short_rules: dict[str, re.Pattern[str]] = {}
        for name in self.short:
            # A first name or alias may also be a common word ("Will", "bill"): only its capital letter matches.
            lead = re.escape(name[0].upper())
            rule = re.compile(r"(?<!\w)" + lead + "(?i:" + _loose(name[1:]) + r")(?!\w)")
            self.short_rules[name] = rule
            self._weak.append((rule, FORGOTTEN_NAME))

    def widen(self, names: set[str]) -> None:
        """Replace these first names and aliases wherever they are, as the full name is: nobody else has them and none
        is an ordinary word."""
        self._wide = [(self.short_rules[n], FORGOTTEN_NAME) for n in self.short if n in names]
        self._weak = [(self.short_rules[n], FORGOTTEN_NAME) for n in self.short if n not in names]

    def say(self, text: str, *, weak: bool = False, names: bool = True) -> str:
        """The text with their full name, addresses and numbers replaced, and their first name and aliases too when
        `weak` is set. With `names` unset no name is replaced, only addresses and numbers."""
        for rule, marker in self._strong:
            if names or marker != FORGOTTEN_NAME:
                text = rule.sub(marker, text)
        if names:
            for rule, marker in self._wide:
                text = rule.sub(marker, text)
        if weak and names:
            for rule, marker in self._weak:
                text = rule.sub(marker, text)
        return text

    def found(self, text: str, *, weak: bool = False) -> bool:
        """Whether the text holds their full name, an address or a number (or, with `weak`, a first name or alias)."""
        return any(rule.search(text) for rule, _ in (*self._strong, *self._wide)) or (
            weak and any(rule.search(text) for rule, _ in self._weak)
        )

    def from_sender(self, text: str) -> bool:
        """Whether a sender line is theirs: only one of their addresses proves it."""
        return any(rule.search(text) for rule in self._address)

    def named_sender(self, text: str) -> bool:
        """Whether a sender line shows one of their names but none of their addresses: it may be them, or someone else
        with the same name, so the person decides."""
        names = [*([self._full_rule] if self._full_rule else []), *(rule for rule, _ in self._wide)]
        return not self.from_sender(text) and any(rule.search(text) for rule in names)


def refers_to(value: Any, person: str | Collection[str]) -> bool:
    """Whether a stored value refers to the person by id anywhere inside it, a map's keys included. `person` is their
    id, or every id they have had (`them`)."""
    ids = (person,) if isinstance(person, str) else person
    if isinstance(value, str):
        return value in ids
    if isinstance(value, list):
        return any(refers_to(v, ids) for v in value)
    if isinstance(value, dict):
        return any(k in ids or refers_to(v, ids) for k, v in value.items())
    return False


def them(view: Any, person_id: str) -> frozenset[str]:
    """Every id the person has had: their entry's, and those of the entries that were joined into it."""
    from engine.person_same import entries_of

    return frozenset({person_id, *(e.id for e in entries_of(view, person_id))})


def _all_names(view: Any, held: Any) -> dict[str, Any]:
    """What names the person: their own entry's names and ways to reach them, with those of the entries that were
    joined into it, which it may have lost since."""
    from engine.person_same import entries_of

    data = dict(held.data)
    aliases = list(data.get("aliases") or [])
    reach = {f"0/{k}": v for k, v in (data.get("how_to_reach") or {}).items()}
    for n, entry in enumerate(entries_of(view, held.id), 1):
        theirs = entry.data
        aliases += [x for x in (theirs.get("full_name"), theirs.get("first_name"), *(theirs.get("aliases") or [])) if x]
        reach.update({f"{n}/{k}": v for k, v in (theirs.get("how_to_reach") or {}).items()})
    return {**data, "aliases": aliases, "how_to_reach": reach}


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    return []


#: The fields of another person's record that say who they are: a forget never rewrites them, even when that person
#: shares a name or an address with the one forgotten.
IDENTITY_FIELDS = frozenset(
    {"full_name", "first_name", "last_name", "aliases", "alias_sides", "how_to_reach", "name_verified"}
)


def scrub(
    value: Any,
    ids: Identifiers,
    *,
    sources: frozenset[str] = frozenset(),
    requests: frozenset[str] = frozenset(),
    all_quotes: bool = False,
    weak: bool = False,
    names: bool = True,
) -> Any:
    """A copy of a stored value with every copy of the person's names, addresses and phone numbers replaced by its
    marker, and every evidence quote taken from their mail (a quote whose source is one of `sources` or whose request is
    one of `requests`, or any quote when `all_quotes` is set) replaced by the quote marker."""
    if isinstance(value, str):
        return ids.say(value, weak=weak, names=names)
    if isinstance(value, list):
        return [
            scrub(v, ids, sources=sources, requests=requests, all_quotes=all_quotes, weak=weak, names=names)
            for v in value
        ]
    if isinstance(value, dict):
        out = {
            k: scrub(v, ids, sources=sources, requests=requests, all_quotes=all_quotes, weak=weak, names=names)
            for k, v in value.items()
        }
        if isinstance(value.get("quote"), str) and (
            all_quotes or value.get("source") in sources or value.get("request") in requests
        ):
            out["quote"] = FORGOTTEN_QUOTE
        return out
    return value


@dataclass
class Plan:
    """What holds the person, found before anything is written."""

    ids: Identifiers
    snapshots: list[str] = field(default_factory=list)
    sources: frozenset[str] = frozenset()
    requests: frozenset[str] = frozenset()
    files: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    only_theirs: list[tuple[str, str]] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    #: Mail that shows one of their names but none of their addresses: kept unless the person said to include it.
    named_only: list[str] = field(default_factory=list)
    person: str = ""
    #: Every id they have had: this one, and those of the entries that were joined into it.
    them: frozenset[str] = frozenset()
    #: The workspace's own person: no name of theirs is ever replaced on that record.
    you: str | None = None
    #: The person ticked what shows only one of their names: their first name and aliases are replaced in every record,
    #: not only in what is about them.
    named: bool = False

    def knows(self) -> frozenset[str]:
        """The ids of the records that are their mail's content: a case built from one is built from their mail."""
        return frozenset([*self.snapshots, *self.headers, *self.sources, *self.requests, *self.files, *self.questions])


def _head(sources_dir: Path, digest: Any) -> str:
    """The top of a saved text, where a mail's From line is."""
    if not digest:
        return ""
    path = sources_dir / f"{digest}.txt"
    try:
        return path.read_text(encoding="utf-8")[:1000] if path.is_file() else ""
    except (OSError, UnicodeDecodeError):
        return ""


def _sender_lines(sender: Any, author: Any, head: str) -> list[str]:
    lines = [line[5:] for line in head.splitlines()[:6] if line[:5].lower() == "from:"]
    return [str(c) for c in (sender, author, *lines) if c]


def _is_theirs(ids: Identifiers, sender: Any, author: Any, head: str) -> bool:
    return any(ids.from_sender(c) for c in _sender_lines(sender, author, head))


def _names_them(ids: Identifiers, sender: Any, author: Any, head: str) -> bool:
    lines = _sender_lines(sender, author, head)
    return not any(ids.from_sender(c) for c in lines) and any(ids.named_sender(c) for c in lines)


def plan_of(view: Any, person_id: str, root: Path, *, you: str | None = None, with_named_mail: bool = False) -> Plan:
    """Find everything that holds the person, from the person's own record: the mail whose sender is one of their
    addresses (and, with `with_named_mail`, mail that shows only one of their names, and every record that shows
    their first name or an alias), the saved sources and requests made from it, the files kept from their mail, the
    questions they answered, and the records that exist only for them."""
    held = view.get("person", person_id)
    if held is None:
        raise StoreError(f"there is no person {person_id}")
    ids = Identifiers(_all_names(view, held))
    theirs = them(view, person_id)
    ids.widen(_distinct_names(view, theirs, ids))
    sources_dir = root / "sources"
    snapshots = []
    named_only = []
    for s in view.list("snapshot", include_deleted=True):
        if not s.data.get("message"):
            continue
        parts = (s.data["message"].get("sender"), s.data.get("author"), _head(sources_dir, s.data.get("content_hash")))
        if _is_theirs(ids, *parts):
            snapshots.append(s)
        elif _names_them(ids, *parts):
            (snapshots if with_named_mail else named_only).append(s)
    linked = {(s.data["source"], s.data["key"]) for s in snapshots}
    sources = set()
    for src in view.list("source", include_deleted=True):
        watched = src.data.get("watched") or {}
        parts = (None, src.data.get("author"), _head(sources_dir, src.data.get("content_hash")))
        if (
            (watched.get("source"), watched.get("key")) in linked
            or _is_theirs(ids, *parts)
            or (with_named_mail and _names_them(ids, *parts))
            or src.data.get("from_person") in theirs
        ):
            sources.add(src.id)
    requests = {r.id for r in view.list("request", include_deleted=True) if r.data.get("source") in sources}
    only_theirs = [
        ("routing_entry", r.id)
        for r in view.list("routing_entry", include_deleted=True)
        if r.data.get("person") in theirs
    ]
    only_theirs += [
        ("style_note", r.id)
        for r in view.list("style_note", include_deleted=True)
        if r.data.get("audience") in theirs or ids.found(str(r.data.get("audience") or ""))
    ]
    only_theirs += [
        ("standing_yes", r.id)
        for r in view.list("standing_yes", include_deleted=True)
        if r.data.get("person") in theirs
    ]
    headers = [
        h.id
        for h in view.list("mail_header", include_deleted=True)
        if ids.from_sender(str((h.data.get("message") or {}).get("sender") or ""))
        or any(
            ids.from_sender(str(p))
            for name in ("participants", "reply_to")
            for p in (h.data.get("message") or {}).get(name) or []
        )
    ]
    return Plan(
        ids=ids,
        headers=headers,
        snapshots=[s.id for s in snapshots],
        sources=frozenset(sources),
        requests=frozenset(requests),
        files=[f.id for f in view.list("file", include_deleted=True) if f.data.get("from_person") in theirs],
        questions=[
            q.id
            for q in view.list("question", include_deleted=True)
            if q.data.get("answer") and (q.data.get("to") in theirs or q.data.get("source") in sources)
        ],
        only_theirs=only_theirs,
        named_only=[s.id for s in named_only],
        person=person_id,
        them=theirs,
        you=you,
        named=with_named_mail,
    )


def _about(data: dict[str, Any], theirs: Collection[str], ids: Identifiers) -> bool:
    """Whether a record is about the person before any first name counts: it refers to them by id, or holds their full
    name, one of their addresses or one of their numbers."""
    return refers_to(data, theirs) or any(ids.found(s) for s in _strings(data))


def _distinct_names(view: Any, theirs: Collection[str], ids: Identifiers) -> set[str]:
    """Their first names and aliases that name only them, wherever they are: nobody else in the workspace has them, no
    stored words use them as an ordinary (lowercase) word, and no record that is not about them holds them at all."""
    from engine.records import REGISTRY

    others: set[str] = set()
    for person in view.list("person", include_deleted=True):
        if person.id in theirs:
            continue
        data = person.data
        for value in (data.get("first_name"), *(data.get("aliases") or []), data.get("full_name")):
            words = " ".join(str(value or "").split()).casefold()
            if words:
                others.add(words)
                others.update(words.split())
    left = [n for n in ids.short if n.casefold() not in others]
    if not left:
        return set()
    lower = {n: re.compile(r"(?<!\w)" + _loose(n.lower()) + r"(?!\w)") for n in left}
    capital = {n: ids.short_rules[n] for n in left}
    common: set[str] = set()
    for kind in sorted(REGISTRY):
        for record in view.list(kind, include_deleted=True):
            if kind == "person" and record.id in theirs:
                continue
            data = record.data
            if kind == "person":
                data = {k: v for k, v in data.items() if k not in IDENTITY_FIELDS}
            texts = _strings(data)
            about = None
            for name in left:
                if name in common:
                    continue
                if any(lower[name].search(text) for text in texts):
                    common.add(name)
                elif any(capital[name].search(text) for text in texts):
                    if about is None:
                        about = _about(data, theirs, ids)
                    if not about:
                        common.add(name)
            if len(common) == len(left):
                return set()
    return set(left) - common


@dataclass
class Preview:
    """What a forget would change, counted before anything is written: their mail, the mail that shows only one of
    their names and the other records that show only their first name or an alias (both kept unless the person ticks
    them), the files kept from their mail, the other records whose words would change, and the other people whose
    records would."""

    mail: int
    named_only: int
    files: int
    records: int
    people: list[str]
    named_records: int = 0


def preview(view: Any, person_id: str, root: Path, *, you: str | None = None) -> Preview:
    """Count what forgetting the person would reach, reading only."""
    from engine.records import REGISTRY

    plan = plan_of(view, person_id, root, you=you)
    ticked = plan_of(view, person_id, root, you=you, with_named_mail=True)
    records = named = 0
    people: list[str] = []
    mail = set(ticked.snapshots)  # mail that shows only their name is counted as mail, not as a record
    for kind in sorted(REGISTRY):
        for record in view.list(kind, include_deleted=True):
            if kind == "person" and record.id in plan.them:
                continue
            if scoped_changes(kind, record.id, record.data, plan):
                records += 1
                if kind == "person" and not record.deleted:
                    people.append(record.id)
            elif not (kind == "snapshot" and record.id in mail) and scoped_changes(
                kind, record.id, record.data, ticked
            ):
                named += 1
    return Preview(
        mail=len(plan.snapshots),
        named_only=len(plan.named_only),
        files=len(plan.files),
        records=records,
        people=people,
        named_records=named,
    )


def scoped_changes(
    kind: str, record_id: str, data: dict[str, Any], plan: Plan, *, all_quotes: bool = False
) -> dict[str, Any]:
    """The fields of one record (not the forgotten person's own) to write so it no longer holds them, or an empty
    dict. Their full name, addresses and numbers go wherever they are. Their first name and aliases go only from a
    record that refers to them by id or also holds one of those, or from every record when the person ticked it.
    Another person's own name and ways to reach them are never rewritten, and no name at all on the workspace's own
    person."""
    ids = plan.ids
    known = plan.knows()
    weak = (
        plan.named
        or any(s in plan.them or s in known for s in _strings(data))
        or any(ids.found(s) for s in _strings(data))
    )
    names = not (kind == "person" and record_id == plan.you)
    kept = IDENTITY_FIELDS if kind == "person" else frozenset()
    out = {}
    for key, value in data.items():
        if key == "id" or key in kept:
            continue
        clean = scrub(
            value,
            ids,
            sources=plan.sources,
            requests=plan.requests,
            all_quotes=all_quotes,
            weak=weak,
            names=names,
        )
        if clean != value:
            out[key] = clean
    return out


def fields_of(kind: str, models: Any = None) -> list[str] | None:
    """The fields of a record kind whose earlier values the ledger gives up when a forget changed one of its records:
    all of them but the id. The core's kinds, and a plugin's when the transaction's models are passed; None for a kind
    nobody defines."""
    from engine.records import REGISTRY

    model = (models if models is not None else REGISTRY).get(kind)
    return None if model is None else [name for name in model.model_fields if name != "id"]


def reach(tx: Any, store: Any, person_id: str, plan: Plan, ctx: Any, *, root: Path) -> None:
    """Apply the four rules inside the applier's transaction (the person's own record was forgotten first). Every record
    written is noted, and at the end the ledger gives up their earlier values, and also the earlier values of any record
    whose current words are clean but whose history names the person. The transaction keeps the list of what it gave
    up (`tx.redactions`), which `person.forget` writes into the ledger."""
    ids = plan.ids
    linked: set[tuple[str, str]] = set()
    whole: set[tuple[str, str]] = set()
    changed: dict[tuple[str, str], set[str]] = {}

    def write(
        kind: str, record_id: str, changes: dict[str, Any], *, removed: bool = False, all_fields: bool = False
    ) -> None:
        """Change a record, a removed one included (brought back for the write and removed again), and note it."""
        held = tx.get(kind, record_id, include_deleted=True)
        if held is None:
            return
        differs = any(held.data.get(k) != v for k, v in changes.items())
        if not differs and not (removed and not held.deleted):
            return
        version = held.version
        if held.deleted:
            tx.undelete(kind, record_id, ctx, read_version=version)
            version += 1
        changed_record = tx.update(kind, record_id, changes, ctx, read_version=version)
        if removed or held.deleted:
            tx.delete(kind, record_id, ctx, read_version=changed_record.version)
        changed.setdefault((kind, record_id), set()).update(changes)
        if all_fields:
            whole.add((kind, record_id))

    def rewrite(kind: str, record_id: str, *, all_quotes: bool = False) -> None:
        """Replace the person's copies in a record's own words, and note it when anything changed."""
        held = tx.get(kind, record_id, include_deleted=True)
        if held is None:
            return
        changes = scoped_changes(kind, record_id, held.data, plan, all_quotes=all_quotes)
        if changes:
            write(kind, record_id, changes)

    # R1: their mail's snapshots, sources and requests.
    from engine.set_aside import purge_snapshots

    _, _, redact = purge_snapshots(tx, root / "sources", plan.snapshots, ctx, keep_sender=False)
    whole.update((kind, record_id) for kind, record_id, _ in redact)
    for snapshot_id in plan.snapshots:
        held = tx.get("snapshot", snapshot_id, include_deleted=True)
        if held is not None and (held.data.get("message") or {}).get("sender"):
            write("snapshot", snapshot_id, {"message": {**held.data["message"], "sender": None}}, all_fields=True)
    # A kept header (a year of who wrote to whom) that names them goes whole: nothing of it is kept.
    for header_id in plan.headers:
        held = tx.get("mail_header", header_id, include_deleted=True)
        if held is not None:
            gone = {"sender": None, "participants": [], "reply_to": [], "message_id": None, "references": []}
            blank = {**held.data["message"], **gone}
            write("mail_header", header_id, {"title": "", "message": blank}, removed=True, all_fields=True)
    for source_id in sorted(plan.sources):
        held = tx.get("source", source_id, include_deleted=True)
        who = {"watched": None, "author": None, "sender": None, "from_person": None}
        blank = {"title": "", "content_hash": "", "url": None, **who}
        if held is not None and any(held.data.get(k) != v for k, v in blank.items()):
            write("source", source_id, blank, all_fields=True)
    for request_id in sorted(plan.requests):
        held = tx.get("request", request_id, include_deleted=True)
        if held is None:
            continue
        # Answers kept of a try that stopped, and why each was sent back, can quote the mail in words that name nobody.
        changes: dict[str, Any] = {
            "note": None,
            "stopped_answer": None,
            "stopped_rounds": [],
            "held_answer": None,
            "parts": [],
            "press": None,
        }
        if held.data.get("waiting"):
            changes["waiting"] = FORGOTTEN_CONTENT
        if held.data["state"] in _UNFINISHED:
            changes.update(state="done", waiting=FORGOTTEN_CONTENT)
        write("request", request_id, {k: v for k, v in changes.items() if held.data.get(k) != v})
    for run in tx.list("run", include_deleted=True):
        if run.data.get("request") in plan.requests:
            write("run", run.id, {"knowledge": None, "error_detail": None})
    for question_id in plan.questions:
        write("question", question_id, {"answer": FORGOTTEN_ANSWER})
    # R1: the files kept from their mail (the file forget gives up the ledger's values itself).
    from engine.files import forget_record as forget_file

    for file_id in plan.files:
        held = tx.get("file", file_id, include_deleted=True)
        if held is None or (held.deleted and not held.data["sha256"]):
            continue
        version = held.version
        if held.deleted:
            tx.undelete("file", file_id, ctx, read_version=version)
            version += 1
        forget_file(store, tx, file_id, ctx, read_version=version)
    # R2: records that exist only for them.
    blanks = {
        "routing_entry": {
            "text": FORGOTTEN_CONTENT,
            "topic": FORGOTTEN_CONTENT,
            "look_up": None,
            "evidence": None,
            "more_evidence": [],
        },
        "style_note": {
            "text": FORGOTTEN_CONTENT,
            "audience": FORGOTTEN_CONTENT,
            "observation": FORGOTTEN_CONTENT,
            "evidence": None,
            "more_evidence": [],
        },
        "standing_yes": {"address": None},
    }
    for kind, record_id in plan.only_theirs:
        write(kind, record_id, blanks[kind], removed=True, all_fields=True)
    # R3: long texts, then every record's own words (a plugin's short text fields too; its long texts are its own).
    _rewrite_texts(tx, store, plan, write)
    for kind in sorted({row["kind"] for row in tx.sql("SELECT DISTINCT kind FROM records")}):
        if fields_of(kind, tx.models) is None:
            continue
        for record in tx.list(kind, include_deleted=True):
            if kind == "person" and record.id in plan.them:
                continue
            if refers_to(record.data, plan.them):
                linked.add((kind, record.id))
            rewrite(kind, record.id, all_quotes=kind == "changeset" and record.data.get("request") in plan.requests)
    quiet_reads.forget_facts(tx)
    # What the ledger gives up: every record changed above (all the fields of one kept only for them, the changed fields
    # of one that stays), then whatever else in the history still names them.
    for kind, record_id in sorted(whole):
        tx.redact_ledger(kind, record_id, fields_of(kind, tx.models) or [])
    for (kind, record_id), fields in sorted(changed.items()):
        if (kind, record_id) not in whole:
            tx.redact_ledger(kind, record_id, sorted(fields))
    _redact_history(tx, ids, plan, linked)


def _redact_history(tx: Any, ids: Identifiers, plan: Plan, linked: set[tuple[str, str]]) -> None:
    """Give up what the history still holds of them: a ledger entry whose earlier or later value names them (a record
    whose current words are clean was once edited from words that did), and each evidence quote that names them or is
    taken from their mail. Records the forget gave up already are skipped."""
    done = set(tx.redactions)
    fields: dict[tuple[str, str], set[str]] = {}
    plain: set[tuple[str, str]] = set()
    for row in tx.sql("SELECT kind, record_id, field, before, after, evidence FROM ledger").fetchall():
        kind, record_id, field = row["kind"], row["record_id"], row["field"]
        if (
            field is not None
            and (kind, record_id, field) not in done
            and any(
                row[key] is not None and ids.found(row[key], weak=plan.named or (kind, record_id) in linked)
                for key in ("before", "after")
            )
        ):
            fields.setdefault((kind, record_id), set()).add(field)
            continue
        quote = _quote_of(row["evidence"])
        if quote is not None and ids.found(quote) and _source_of(row["evidence"]) not in plan.sources:
            plain.add((kind, record_id))
    for (kind, record_id), names in sorted(fields.items()):
        tx.redact_ledger(kind, record_id, sorted(names))
    for kind, record_id in sorted(plain):
        tx.redact_evidence(kind, record_id)
    for source_id in sorted(plan.sources):
        tx.redact_quotes_from(source_id)


def _quote_of(evidence: Any) -> str | None:
    import json

    try:
        found = json.loads(evidence) if evidence else None
    except ValueError:
        return None
    return found.get("quote") if isinstance(found, dict) and isinstance(found.get("quote"), str) else None


def _source_of(evidence: Any) -> str | None:
    import json

    try:
        found = json.loads(evidence) if evidence else None
    except ValueError:
        return None
    return found.get("source") if isinstance(found, dict) else None


def reach_list(tx: Any) -> list[list[str]]:
    """What this transaction gave up, as the list the ledger keeps: [kind, record id, field], each once, in order."""
    return [list(item) for item in dict.fromkeys(tx.redactions)]


def reached_in(entries: Any) -> tuple[dict[tuple[str, str], set[str]], set[tuple[str, str]], set[str]]:
    """What forgets listed, found in ledger entries (dicts): {(kind, id): fields}, the (kind, id) whose evidence quotes
    go, and the sources whose quotes go wherever they are."""
    fields: dict[tuple[str, str], set[str]] = {}
    evidence: set[tuple[str, str]] = set()
    cited: set[str] = set()
    for entry in entries:
        if entry.get("kind") != "person" or entry.get("field") != REACH_FIELD or not entry.get("after"):
            continue
        for kind, record_id, name in entry["after"]:
            if name == EVIDENCE_QUOTE:
                evidence.add((kind, record_id))
            elif name == QUOTED_FROM:
                cited.add(record_id)
            else:
                fields.setdefault((kind, record_id), set()).add(name)
    return fields, evidence, cited


def redact_entry(
    entry: dict[str, Any],
    reached: tuple[dict[tuple[str, str], set[str]], set[tuple[str, str]], set[str]],
) -> dict[str, Any]:
    """A ledger entry (dict) with what the forgets' lists give up applied, as the store applies it: the before and after
    values of a listed field and the evidence quote it carried."""
    fields, evidence, cited = reached
    key = (entry.get("kind"), entry.get("record_id"))
    blank_quote = key in evidence
    if entry.get("field") is not None and entry["field"] in fields.get(key, ()):
        entry = {**entry, "before": None, "after": None}
        blank_quote = True
    found = entry.get("evidence")
    if isinstance(found, dict) and found.get("source") in cited:
        blank_quote = True
    if blank_quote and isinstance(found, dict) and found.get("quote") not in (None, FORGOTTEN_QUOTE):
        entry = {**entry, "evidence": {**found, "quote": FORGOTTEN_QUOTE}}
    return entry


def _rewrite_texts(tx: Any, store: Any, plan: Plan, write: Any) -> None:
    """Rewrite the stored long texts of the core's own records that hold the person: each version gets the new text's
    hash, words and authorship, and the field of the record that held the old hash holds the new one."""
    from engine import texts

    ids = plan.ids
    made: dict[tuple[str, bool, bool], tuple[str, str]] = {}
    for version in tx.list("text_version", include_deleted=True):
        data = version.data
        if "/" in data["owner_kind"]:
            continue  # a plugin's text is its writer's own work
        old = data["sha256"]
        owner = tx.get(data["owner_kind"], data["owner_id"], include_deleted=True)
        names = not (data["owner_kind"] == "person" and data["owner_id"] == plan.you)
        by_id = owner is not None and refers_to(owner.data, plan.them)
        key = (old, by_id, names)
        if key not in made:
            try:
                text = texts.read_text(store, old)
            except (OSError, ValueError):
                continue
            clean = ids.say(text, weak=plan.named or by_id or ids.found(text), names=names)
            if clean == text:
                continue
            made[key] = (texts.store_text(store, clean), clean)
        if key not in made:
            continue
        digest, clean = made[key]
        original = texts.read_text(store, old)
        old_units = texts.units_of(store, data["format"], original)
        new_units = texts.units_of(store, data["format"], clean)
        spans = data["authorship"]
        if len(old_units) == len(new_units):
            authors = texts.unit_authors(spans, old_units)
            spans = [
                {**span, "words": texts.words(clean[span["start"] : span["end"]])}
                for span in texts.spans_for(new_units, authors)
            ]
        write("text_version", version.id, {"sha256": digest, "words": texts.words(clean), "authorship": spans})
        if owner is not None and owner.data.get(data["field"]) == old:
            write(data["owner_kind"], owner.id, {data["field"]: digest})


@dataclass(frozen=True)
class Hashes:
    """The hashes of the files a workspace keeps outside its database, as its records hold them."""

    sources: frozenset[str]
    texts: frozenset[str]
    files: frozenset[str]


def held_hashes(rows: Any) -> Hashes:
    """What the records (`(kind, data)` pairs, removed ones included) still hold of the saved texts, the long texts and
    the stored files."""
    sources: set[str] = set()
    texts: set[str] = set()
    files: set[str] = set()
    for kind, data in rows:
        if kind in ("snapshot", "source"):
            sources.add(data.get("content_hash") or "")
        elif kind == "text_version":
            texts.add(data.get("sha256") or "")
        elif kind == "file":
            files.add(data.get("sha256") or "")
    return Hashes(frozenset(sources - {""}), frozenset(texts - {""}), frozenset(files - {""}))


def held_by(view: Any) -> Hashes:
    return held_hashes(
        (kind, record.data)
        for kind in ("snapshot", "source", "text_version", "file")
        for record in view.list(kind, include_deleted=True)
    )


def drop_gone(root: Path, before: Hashes, after: Hashes, *, files: bool = True) -> list[str]:
    """Delete the saved texts, long texts and stored files that records held before and no longer hold. A file that
    can't be deleted (another program holds it) is skipped and the rest go on; returns the paths left, relative to the
    workspace."""
    from engine.files import blob_path_in

    paths = [root / "sources" / f"{digest}.txt" for digest in before.sources - after.sources]
    paths += [root / "texts" / digest[:2] / f"{digest}.txt" for digest in before.texts - after.texts]
    if files:
        paths += [blob_path_in(root, digest) for digest in before.files - after.files]
    left = []
    for path in sorted(paths):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            left.append(path.relative_to(root).as_posix())
            continue
        if path.parent.name != "sources":
            with contextlib.suppress(OSError):
                path.parent.rmdir()
    return left


@dataclass(frozen=True)
class EvalChanges:
    """What forgetting does to the private evaluation cases: the files removed and the files written again without
    the person, by their path relative to the workspace."""

    remove: tuple[str, ...]
    rewrite: dict[str, str]


def plan_evals(root: Path, plan: Plan, *, as_left: EvalChanges | None = None) -> EvalChanges:
    """The private evaluation cases (`evals/`) that copy their mail or name them, to remove, and the shared starting
    files and notes the others read, with the person's copies replaced. `as_left` is what earlier forgets still have to
    do to them: a file is read as they will leave it. Reads only."""
    from engine.yaml_load import load_yaml

    folder = root / "evals"
    if not folder.is_dir():
        return EvalChanges((), {})
    known = [re.compile(r"(?<![A-Za-z0-9-])" + re.escape(i) + r"(?![A-Za-z0-9])") for i in sorted(plan.knows())]
    as_left = as_left or EvalChanges((), {})
    remove: list[str] = []
    rewrite: dict[str, str] = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        name = path.relative_to(root).as_posix()
        if name in as_left.remove:
            continue
        text = as_left.rewrite.get(name, text)
        is_case = False
        if path.suffix in (".yaml", ".yml"):
            with contextlib.suppress(Exception):
                is_case = isinstance(load_yaml(text), dict)
        if is_case and (plan.ids.found(text) or any(rule.search(text) for rule in known)):
            remove.append(name)
        elif (clean := plan.ids.say(text)) != text:
            rewrite[name] = clean
    return EvalChanges(tuple(remove), rewrite)


def apply_evals(root: Path, changes: EvalChanges) -> EvalChanges:
    """Carry out `changes`; a file that can't be removed or written (another program holds it) is skipped and the rest
    go on. Returns what is left to do."""
    remove = []
    for name in changes.remove:
        try:
            (root / name).unlink(missing_ok=True)
        except OSError:
            remove.append(name)
    rewrite = {}
    for name, text in changes.rewrite.items():
        path = root / name
        if not path.is_file():
            continue
        try:
            write_whole(path, text)
        except OSError:
            rewrite[name] = text
    return EvalChanges(tuple(remove), rewrite)


def forget_evals(root: Path, plan: Plan) -> list[str]:
    """Remove the private evaluation cases that copy their mail or name them, and replace the person's copies in the
    shared starting files and notes the others read. Returns the names removed."""
    changes = plan_evals(root, plan)
    left = apply_evals(root, changes)
    return [Path(name).name for name in changes.remove if name not in left.remove]
