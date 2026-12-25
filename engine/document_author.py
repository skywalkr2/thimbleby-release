"""Whose words a document holds (design 6.32, "Whose words a document holds"): one the person dropped in their capture
folder, or handed in on its own.

A document's own author fields are never proof: whoever made the file set them. So no document is the person's own by
what it says of itself, their own name in it included. One that names somebody else the workspace knows is outside
content; any other is outside content too, with one question to the person: one for each name, and one for the files
that name nobody. Nothing waits for the answer. What the person typed beside a file comes first, and settles it with no
question.

The answer is the person's press on that question and nothing else: no op writes a `document_author` record or answers
the question, and no word of a document is looked at here. "I wrote it" holds for the files the question names, by
their bytes, and never for a name. It makes the inputs read from them the person's own words and asks the applier's
checks again about what was held from them (`applier.let_through_as_own`), with no second reading. "Someone else did"
holds for the name, unless the name is the person's. A name in a file's fields never enters a packet; where a question
shows one it is cleaned like any other words from outside.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from engine import intake
from engine.language_words import language_words
from engine.names import People
from engine.own_accounts import own_names
from engine.storage import StoreError, WriteContext

#: What a question about whose words a document holds resolves, and the kind of record its answer is kept as.
QUESTION = "document_author"
RECORD = "document_author"
#: How many files a question names before it says how many more there are.
NAMED_FILES = 3

_ASKED = WriteContext(actor="watcher", trust="untrusted", op="document.ask")
_PM = WriteContext(actor="pm", trust="trusted", op="document.answer")
_REMOVED = WriteContext(actor="pm", trust="trusted", op="document.remove")


def fold(name: str) -> str:
    """A name as two spellings of it are compared: one space between words, no case."""
    return " ".join(str(name).split()).casefold()


# ---- the rule --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Whose:
    """Whose words a document holds. `own`: the person's. `asks`: the name to ask them about, empty for a file that
    names nobody, None when nothing is asked. `answer`: the id of the person's answer it rests on."""

    own: bool
    asks: str | None = None
    answer: str | None = None


OUTSIDE = Whose(False)


def answers(view: Any) -> list[Any]:
    """What the person answered and hasn't removed, the latest first."""
    return sorted(view.list(RECORD), key=lambda r: str(r.data["answered_at"]), reverse=True)


def _names_of(record: Mapping[str, Any]) -> set[str]:
    return {fold(n) for n in [record.get("full_name") or "", *(record.get("aliases") or [])] if n}


def is_persons_name(people: People, cfg: Any, name: str) -> bool:
    """Whether a name is one of the person's: their name in full, another name kept for them or an address of theirs,
    one they share with somebody else too. A first name alone is not."""
    key = fold(name)
    if key in {fold(n) for n in own_names(cfg)} | {fold(a) for a in people.own_addresses}:
        return True
    return people.pm is not None and key in _names_of(people.records.get(people.pm) or {})


def _is_somebody_else(people: People, name: str) -> bool:
    """Whether a name that isn't the person's is somebody else's on file."""
    key = fold(name)
    if any(key in _names_of(record) for record in people.records.values()):
        return True
    found = people.resolve(name)
    return found.status == "ok" and found.person != people.pm


def named_in(store: Any, cfg: Any, sender: str) -> tuple[str, ...]:
    """The one name to go by in a mail's From entry: the part of it that is the person's, their name or an address of
    theirs, else the name written, or the address with none. Empty for a mail that names nobody."""
    from engine.mail_addresses import one

    entry = one(sender)
    written = [w for w in (entry.name, entry.email) if w]
    people = People(store, cfg)
    return tuple([w for w in written if is_persons_name(people, cfg, w)][:1] or written[:1])


def whose(view: Any, people: People, cfg: Any, authors: Sequence[str], digests: Iterable[str]) -> Whose:
    """The one rule for a document nothing was typed beside: whose words it holds, by what the person answered before
    and the names in its own author fields (`authors`), which never make it theirs. `digests` are the hashes of its
    bytes: this version's, and an earlier version's it takes the place of."""
    kept = answers(view)
    known = set(digests)
    for record in kept:
        if known & {f["digest"] for f in record.data["files"]}:
            return Whose(record.data["mine"], None, record.id)
    not_theirs = {fold(r.data["name"]): r.id for r in kept if r.data["name"] and not r.data["mine"]}
    asks: str | None = None
    about_person = False
    for name in authors:
        if is_persons_name(people, cfg, name):
            theirs = True
        elif fold(name) in not_theirs:
            return Whose(False, None, not_theirs[fold(name)])
        elif _is_somebody_else(people, name):
            return OUTSIDE
        else:
            theirs = False
        # A name nobody knows is asked about before the person's own, since an answer about it can hold for later files.
        if asks is None or (about_person and not theirs):
            asks, about_person = name, theirs
    return Whose(False, asks or "")


def _phrase(words: Iterable[str]) -> str:
    return "|".join(r"\s+".join(re.escape(part) for part in w.split()) for w in sorted(words, key=len, reverse=True))


def said_own(cfg: Any, note: str) -> bool:
    """Whether what the person typed beside a document says they wrote it: a sentence that is one of the configured
    phrases, or starts with one and a comma. Never a question, nor a note that repeats somebody else's words."""
    phrases = language_words(cfg.language, "own_document_phrases")
    if not phrases or intake.repeats_someone(note, cfg.language.reported_speech):
        return False
    text = note.replace("\u2019", "'")
    return re.search(rf"(?im)(?:^|[.;!?]\s)\s*(?:{_phrase(phrases)})\s*(?:$|[.,;!])", text) is not None


def said_others(cfg: Any, note: str) -> bool:
    """Whether what the person typed beside a document has a word that says it came from somebody else."""
    words = language_words(cfg.language, "others_document_words")
    text = note.replace("\u2019", "'")
    return bool(words) and re.search(rf"(?i)(?<!\w)(?:{_phrase(words)})(?!\w)", text) is not None


def handed(
    view: Any, people: People, cfg: Any, file: Any, *, note: str, came_from: str | None, mine: bool = False
) -> Whose:
    """Whose words a file handed in, or attached to the person's own mail, holds: what the person said with it first
    (`mine`, that they wrote it; `came_from`, whom they got it from; or a note), and the rule when they said nothing. A
    note that doesn't say whose the file is leaves it outside content, and only a file that names the person is asked
    about. A file of plain text they say nothing of stays outside content, as anything pasted beside a note is, and so
    does a mail whose From line names anyone but them."""
    if mine:
        return Whose(True)
    if file.kind == "text":
        return OUTSIDE
    if came_from:
        return Whose(came_from == people.pm)
    if said_own(cfg, note):
        return Whose(True)
    if said_others(cfg, note):
        return OUTSIDE
    names_them = any(is_persons_name(people, cfg, n) for n in file.authors)
    if file.kind == "message" and not names_them:
        return OUTSIDE
    found = whose(view, people, cfg, file.authors, [file.digest])
    if note.strip() and found.asks is not None and not names_them:
        return OUTSIDE
    return found


def one_question(found: Iterable[Whose]) -> bool:
    """Whether the documents of one input that aren't the person's own are all asked about by one name, so that the
    one answer settles the whole input. When it wouldn't, nothing is asked."""
    asks = {None if w.asks is None else fold(w.asks) for w in found if not w.own}
    return len(asks) == 1 and None not in asks


# ---- a document in a capture folder ----------------------------------------------------------------------------------


def of_version(view: Any, people: People, cfg: Any, source: str, file: Any, before: Any) -> Whose:
    """Whose words a version of a document in a capture folder holds. A version whose author fields are the ones of
    the version `before` it is read as that one was, as long as the person's answer it rested on still stands; so is a
    file put back under another name. Any other is worked out afresh, and so is one read as the person's own with no
    answer of theirs."""
    earlier = (before.data.get("document") if before is not None else None) or None
    authors = list(file.authors)
    if earlier is None:
        # A renamed file is the same bytes under another key.
        earlier = next(
            (
                d
                for s in view.find("snapshot", {"source": source})
                if (d := s.data.get("document")) and d["digest"] == file.digest and d["asks"] is None and d["answer"]
            ),
            None,
        )
    if earlier is None or list(earlier["authors"]) != authors:
        return whose(view, people, cfg, authors, [file.digest])
    stands = view.get(RECORD, earlier["answer"]) is not None if earlier["answer"] else not earlier["own"]
    if earlier["asks"] is None and stands:
        return Whose(earlier["own"], None, earlier["answer"])
    return whose(view, people, cfg, authors, [file.digest, earlier["digest"]])


def snapshot_of(file: Any, found: Whose) -> dict[str, Any]:
    """What a snapshot keeps of a document and how it was read."""
    return {
        "authors": list(file.authors),
        "digest": file.digest,
        "own": found.own,
        "asks": found.asks,
        "answer": found.answer,
    }


def ask_for_folder(ws: Any, store: Any, cfg: Any, source: str) -> str | None:
    """Ask about the documents of a capture folder that were read as outside content because nothing says whose they
    are, all in one go. It looks at what is saved, not at what this read took in, so a stop before the question was
    written only puts it off."""
    view = store.read()
    waiting = []
    for snap in view.find("snapshot", {"source": source}):
        document = snap.data.get("document")
        if not document or document["asks"] is None or snap.data["gone"] or not snap.data.get("handed_in"):
            continue
        request = view.get("request", snap.data["handed_in"])
        if request is not None and request.data.get("source"):
            waiting.append(Asked(snap.data["title"], document["digest"], request.data["source"], document["authors"]))
    return ask(ws, store, cfg, waiting)


# ---- the question ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    """One document the person is asked about: its name, the hash of its bytes, the input it was read as, and the
    names in its own author fields."""

    title: str
    digest: str
    source: str
    authors: Sequence[str] = ()


def _questions(view: Any) -> list[Any]:
    return [q for q in view.list("question") if (q.data.get("resolves") or {}).get("kind") == QUESTION]


def is_about_author(question: Mapping[str, Any]) -> bool:
    """Whether a question asks whose words a document holds."""
    return (question.get("resolves") or {}).get("kind") == QUESTION


def ask(ws: Any, store: Any, cfg: Any, documents: Iterable[Asked]) -> str | None:
    """Ask the person about documents nothing says the author of: one open question for each name, and one for all the
    files that name nobody, which later files are added to. A document asked about before isn't asked about again, nor
    a name whose question the person dropped, unless it is their own; one they answered for while it was read joins
    that answer. Returns the last question written, None when nothing new is asked, or when the person isn't known."""
    documents = list(documents)
    pm = cfg.workspace.user.person
    if not documents or not pm or store.read().get("person", pm) is None:
        return None
    people = People(store, cfg)
    written: str | None = None
    joining: list[tuple[str, dict[str, Any]]] = []
    with store.transaction() as tx:
        before = _questions(tx)
        asked = {item["source"] for q in before for item in q.data["resolves"]["items"]}
        groups: dict[str, list[Asked]] = {}
        names: dict[str, str] = {}
        for document in documents:
            if document.source in asked:
                continue
            found = whose(tx, people, cfg, document.authors, [document.digest])
            if found.asks is None:
                if found.own and found.answer and (kept := tx.get(RECORD, found.answer)).data.get("question"):
                    joining.append((kept.data["question"], _item(document)))
                continue
            groups.setdefault(fold(found.asks), []).append(document)
            names.setdefault(fold(found.asks), found.asks)
        for key, group in groups.items():
            same = [q for q in before if fold(q.data["resolves"]["name"]) == key]
            dropped = [q for q in same if q.data["status"] == "dropped"]
            own_name = bool(key) and is_persons_name(people, cfg, names[key])
            if key and dropped and not own_name:
                continue
            passed = {i["digest"] for q in dropped for i in q.data["resolves"]["items"]}
            new = [_item(d) for d in group if d.digest not in passed]
            if not new:
                continue
            open_one = next((q for q in same if q.data["status"] == "open"), None)
            items = [*(open_one.data["resolves"]["items"] if open_one is not None else []), *new]
            data = _worded(cfg, names[key], items, own_name)
            if open_one is None:
                written = tx.create("question", {"to": pm, "kind": "decision", **data}, _ASKED).id
            else:
                tx.update("question", open_one.id, data, _ASKED, read_version=open_one.version)
                written = open_one.id
    for question_id, item in joining:
        _join(ws, store, cfg, question_id, item)
    return written


def _item(document: Asked) -> dict[str, Any]:
    return {
        "title": shown(document.title),
        "digest": document.digest,
        "source": document.source,
        "authors": list(document.authors),
    }


def _join(ws: Any, store: Any, cfg: Any, question_id: str, item: dict[str, Any]) -> None:
    """A document read as outside content in the moment the person said they wrote that very file: it is one of the
    documents that answer was about."""
    with store.transaction() as tx:
        question = tx.get("question", question_id)
        if question is None or question.data["status"] != "answered":
            return
        resolves = {**question.data["resolves"], "items": [*question.data["resolves"]["items"], item]}
        tx.update("question", question_id, {"resolves": resolves}, _ASKED, read_version=question.version)
    _carry_out(ws, store, cfg, question_id, datetime.now(UTC))


def shown(words: str) -> str:
    """A file's name or an author's as a question shows it, cleaned as any words from outside are."""
    from engine.watch import _outside_words

    return _outside_words(words)


def _worded(cfg: Any, name: str, items: list[dict[str, Any]], own_name: bool) -> dict[str, Any]:
    """The question's words for the files it is about: each file's name once, up to `NAMED_FILES`, and how many more.
    `own_name`: the name is the person's, which the question says in plain words."""
    from engine.sides import word

    titles = list(dict.fromkeys(i["title"] for i in items))
    many = "one" if len(titles) == 1 else "other"
    key = f"{'yours' if own_name else 'named' if name else 'none'}.{many}"
    files = ", ".join(f'"{t}"' for t in titles[:NAMED_FILES])
    if len(titles) > NAMED_FILES:
        files = word(cfg, "documents.ask.more").format(files=files, more=len(titles) - NAMED_FILES)
    told = {"file": titles[0], "files": files, "count": len(titles), "name": shown(name)}
    return {
        "title": word(cfg, f"documents.ask.title.{key}").format(**told),
        "text": word(cfg, f"documents.ask.text.{key}").format(**told),
        "resolves": {"kind": QUESTION, "name": name, "items": items},
    }


def choices(cfg: Any, question: Mapping[str, Any]) -> tuple[str, str]:
    """The words of the question's two answers: the person wrote it (or them, for several files), or somebody else."""
    from engine.sides import word

    titles = {i["title"] for i in question["resolves"]["items"]}
    mine = word(cfg, f"documents.answer.mine.{'one' if len(titles) == 1 else 'other'}")
    return mine, word(cfg, "documents.answer.theirs")


# ---- the person's answer ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answered:
    """What the person's press did: the answer kept, and how many held changes went in because of it."""

    record: str
    let_through: int = 0


def answer(ws: Any, store: Any, cfg: Any, question_id: str, mine: bool, now: datetime | None = None) -> Answered:
    """The person's press on the question: they wrote these documents, or somebody else did. "I wrote it" is kept for
    the files by their content, and so is "Someone else did" when they name nobody or the person; for any other name
    that is kept for the name. "I wrote it" makes the inputs read from them the person's own words, and lets in what
    was held only because they weren't. Pressing the same answer again changes nothing."""
    now = now or datetime.now(UTC)
    question = store.read().get("question", question_id)
    if question is None or not is_about_author(question.data):
        raise StoreError("That isn't a question about who wrote a document.")
    if question.data["status"] != "open":
        kept = _answer_of(store.read(), question_id)
        if kept is None or kept.data["mine"] != mine:
            raise StoreError("That question was answered already.")
        # Pressed twice, or a stop came before the first press was carried out.
        return Answered(kept.id, _carry_out(ws, store, cfg, question_id, now))
    resolves = question.data["resolves"]
    name = "" if mine or is_persons_name(People(store, cfg), cfg, resolves["name"]) else resolves["name"]
    data = {
        "name": name,
        "mine": mine,
        "files": [] if name else _files(resolves["items"]),
        "person": cfg.workspace.user.person,
        "question": question_id,
        "answered_at": now.isoformat(),
    }
    said = choices(cfg, question.data)[0 if mine else 1]
    with store.transaction() as tx:
        for other in answers(tx):
            if name and fold(other.data["name"]) == fold(name):
                tx.delete(RECORD, other.id, _PM, read_version=other.version)  # the latest word on a name stands
        record = tx.create(RECORD, data, _PM).id
        tx.update("question", question_id, {"status": "answered", "answer": said}, _PM, read_version=question.version)
    return Answered(record, _carry_out(ws, store, cfg, question_id, now))


def _carry_out(ws: Any, store: Any, cfg: Any, question_id: str, now: datetime) -> int:
    """Do what an answered question's answer says to the documents it was about: each version kept of them says whose
    it is, the inputs that are the person's own become so, and what was held from them only for that goes in. Doing it
    twice changes nothing. Returns how many held changes the answer has let in."""
    resolves = store.read().get("question", question_id).data["resolves"]
    settled = _settle_versions(store, People(store, cfg), cfg, resolves)
    went: list[tuple[str, int]] = []
    for item in resolves["items"]:
        if settled[item["source"]].own:
            went += make_own(ws, store, cfg, item["source"], now)
    let_through = [list(pair) for pair in dict.fromkeys([*_pairs(resolves), *went])]
    if went:
        with store.transaction() as tx:
            cur = tx.get("question", question_id)
            changes = {"resolves": {**cur.data["resolves"], "let_through": let_through}}
            tx.update("question", question_id, changes, _PM, read_version=cur.version)
    return len(let_through)


def _pairs(resolves: Mapping[str, Any]) -> list[tuple[str, int]]:
    """The held changes an answer let in, as (changeset, index)."""
    return [(changeset, index) for changeset, index in resolves.get("let_through") or []]


def _files(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    return list({i["digest"]: {"title": i["title"], "digest": i["digest"]} for i in items}.values())


def _answer_of(view: Any, question_id: str) -> Any:
    return next((r for r in answers(view) if r.data.get("question") == question_id), None)


def _settle_versions(store: Any, people: People, cfg: Any, resolves: Mapping[str, Any]) -> dict[str, Whose]:
    """Work the rule out again for each document a question was about, and for each version kept of them, now that the
    question is answered or open again. Returns whose each input is."""
    view = store.read()
    by_digest = {i["digest"]: whose(view, people, cfg, i["authors"], [i["digest"]]) for i in resolves["items"]}
    found: dict[str, Whose] = {}
    for item in resolves["items"]:
        # Several documents handed in at once are one input: it is the person's own only when each of them is.
        if item["source"] not in found or found[item["source"]].own:
            found[item["source"]] = by_digest[item["digest"]]
    with store.transaction() as tx:
        for snap in tx.list("snapshot"):
            document = snap.data.get("document")
            now = by_digest.get(document["digest"]) if document else None
            if now is None:
                continue
            changes = {"document": {**document, "own": now.own, "asks": now.asks, "answer": now.answer}}
            if changes["document"] != document:
                tx.update("snapshot", snap.id, changes, _PM, read_version=snap.version)
    return found


def make_own(ws: Any, store: Any, cfg: Any, source_id: str, now: datetime) -> list[tuple[str, int]]:
    """Mark an input as the person's own words and let in what was held from it only because it wasn't."""
    from engine.applier import let_through_as_own

    text = intake.source_text(ws, store, source_id)
    own = intake.own_source(store, cfg, text)
    with store.transaction() as tx:
        source = tx.get("source", source_id)
        if source is None:
            return []
        if source.data["trust"] != "trusted":
            tx.update("source", source_id, own, _PM, read_version=source.version)
    return let_through_as_own(store, cfg, source_id, text, now=now)


def let_through_late(store: Any, cfg: Any, source_id: str | None, text: str, now: datetime) -> None:
    """A document the person said is theirs while the assistant was reading it as outside content: what that reading
    left held only for that goes in as it would have, and Undo of the answer takes it back with the rest."""
    from engine.applier import let_through_as_own

    question = _own_since(store.read(), source_id)
    if question is None or not (went := let_through_as_own(store, cfg, source_id, text, now=now)):
        return
    with store.transaction() as tx:
        cur = tx.get("question", question.id)
        let_through = [list(pair) for pair in [*_pairs(cur.data["resolves"]), *went]]
        changes = {"resolves": {**cur.data["resolves"], "let_through": let_through}}
        tx.update("question", question.id, changes, _PM, read_version=cur.version)


def _own_since(view: Any, source_id: str | None) -> Any:
    """The question whose answer made an input the person's own, when one did."""
    source = view.get("source", source_id) if source_id else None
    if source is None or source.data.get("trust") != "trusted":
        return None
    for q in _questions(view):
        if q.data["status"] == "answered" and any(i["source"] == source_id for i in q.data["resolves"]["items"]):
            kept = _answer_of(view, q.id)
            if kept is not None and kept.data["mine"]:
                return q
    return None


def take_back(store: Any, cfg: Any, question_id: str) -> None:
    """Undo of the person's answer: what it let in is held again, the documents are outside content again, the answer is
    forgotten and the question is open."""
    from engine.applier import unrelease_held

    question = store.read().get("question", question_id)
    if question is None or not is_about_author(question.data) or question.data["status"] != "answered":
        raise StoreError("There is no answer to take back.")
    resolves = question.data["resolves"]
    for changeset_id, index in reversed(_pairs(resolves)):
        cs = store.read().get("changeset", changeset_id)
        if cs is not None and cs.data["ops"][index]["status"] == "applied" and "held_reason" in cs.data["ops"][index]:
            unrelease_held(store, changeset_id, index)
    kept = _answer_of(store.read(), question_id)
    with store.transaction() as tx:
        if kept is not None:
            tx.delete(RECORD, kept.id, _PM, read_version=kept.version)
        for item in resolves["items"]:
            source = tx.get("source", item["source"])
            if source is not None and source.data["trust"] == "trusted":
                outside = {"trust": "untrusted", "author": None, "reported": False}
                tx.update("source", source.id, outside, _PM, read_version=source.version)
        cur = tx.get("question", question_id)
        opened = {k: v for k, v in resolves.items() if k != "let_through"}
        changes = {"status": "open", "answer": None, "resolves": opened}
        tx.update("question", question_id, changes, _PM, read_version=cur.version)
    _settle_versions(store, People(store, cfg), cfg, resolves)


# ---- what Knowledge lists --------------------------------------------------------------------------------------------


def remove(store: Any, record_id: str) -> None:
    """The person takes an answer away in Knowledge: later files are asked about again. What was read
    stays as it was."""
    with store.transaction() as tx:
        record = tx.get(RECORD, record_id)
        if record is None:
            raise StoreError("That isn't kept any more.")
        tx.delete(RECORD, record_id, _REMOVED, read_version=record.version)


def put_back(store: Any, record_id: str) -> None:
    """Undo of `remove`."""
    with store.transaction() as tx:
        record = tx.get(RECORD, record_id, include_deleted=True)
        if record is None or not record.deleted:
            raise StoreError("There is nothing to put back.")
        tx.undelete(RECORD, record_id, _REMOVED, read_version=record.version)
