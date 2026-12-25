"""The person's own word on which files are one document (design 6.2, "Versions of one document"): "Same document
as", "Not the same document" and the answer to "Which copy is the current one?".

A choice is a change to the `watch.versions` settings (`same_document`, `not_same`, `current`), saved the way the
Settings screen saves, so it is recorded with what it was and what it became, and Undo puts the old values back. A file
is named in a choice by the hash of its text, never its path, so the choice survives the older copy moving into an
archive folder and the current copy being renamed; a file edited in place keeps its choices (`follow_edits`), and an
entry an earlier version wrote as a path is turned into the hash of the file at that path (`migrate_to_hashes`). The
families in `engine.versions` read those settings, so a choice takes effect the next time the folder is read and the
older-version rule never undoes it. A choice is also a correction: it records a signal.

The question "Which copy is the current one?" is asked once for a family whose copies can't be told apart by version
or date (`ask`); its answer names the current copy (`keep_answer`); setting it aside leaves both copies open and
the family unasked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from engine import settings as config_screens
from engine import versions
from engine.storage import StoreError, WriteContext

VERSION_QUESTION = "version"
SAME, NOT_SAME, CURRENT = "watch.versions.same_document", "watch.versions.not_same", "watch.versions.current"
KEYS = ("watch.versions.",)
_ENGINE = WriteContext(actor="engine", trust="trusted", op="versions.ask")
_PM = WriteContext(actor="pm", trust="trusted", op="versions.answer")
UNDO = WriteContext(actor="pm", trust="trusted", op="versions.undo")


@dataclass
class FileAt:
    """A watched file the person's choice is about: its folder's id, its key (path), its title and the hash of its text
    (what a choice names it by)."""

    source: str
    key: str
    title: str
    record: str
    digest: str = ""


@dataclass
class Candidate:
    key: str
    title: str


@dataclass
class Offer:
    """What the person can do about a watched file: link it to one of `others`, or split it from its family."""

    file: FileAt | None = None
    others: list[Candidate] = field(default_factory=list)
    can_split: bool = False
    family: list[str] = field(default_factory=list)


@dataclass
class Changed:
    """What a choice changed in the settings, for the read-back and Undo."""

    changes: list[dict[str, Any]]
    signal: str | None = None


def file_of(view: Any, record_id: str) -> FileAt | None:
    """The watched file a saved copy (a `source` record) came from, or None when it isn't a file in a watched folder."""
    record = view.get("source", record_id)
    watched = (record.data.get("watched") if record is not None else None) or {}
    if record is None or record.data.get("kind") != "watched:folder" or not watched.get("key"):
        return None
    snaps = _snapshots(view, watched["source"])
    now = snaps.get(watched["key"])
    digest = now["content_hash"] if now is not None else record.data.get("content_hash") or ""
    if digest in versions.shared_digests(s.get("content_hash") or "" for s in snaps.values()):
        digest = ""  # a hash another file has too names neither: the choice names this file by its path
    return FileAt(watched["source"], watched["key"], PurePosixPath(watched["key"]).name, record.id, digest)


def _snapshots(view: Any, source: str) -> dict[str, dict[str, Any]]:
    """The files of a watched folder as it was last read, by key (path), not counting any that are gone or deleted."""
    return {
        s.data["key"]: s.data
        for s in view.find("snapshot", {"source": source})
        if not s.data.get("gone") and not s.data.get("deleted")
    }


def _canonical(names: list[str], snaps: dict[str, dict[str, Any]]) -> list[str]:
    """A choice's entries with each path of a file in the folder written as that file's hash; any other entry (a hash,
    a path no file has now, or a path whose file's hash another file has too or is that of no text) as it was."""
    shared = versions.shared_digests(s.get("content_hash") or "" for s in snaps.values())

    def own(name: str) -> str:
        found = snaps[name].get("content_hash") if name in snaps else None
        return found if found and found not in shared else name

    return [own(n) for n in names]


def _top(key: str, archives: Any) -> str:
    folders = [p for p in PurePosixPath(key).parent.parts if p not in ("", ".")]
    kept = [p for p in folders if p.casefold() not in {a.casefold() for a in archives}]
    return kept[0].casefold() if kept else ""


def offer(view: Any, cfg: Any, record_id: str) -> Offer:
    """What can be done about the file a saved copy came from: the other files in its top folder to link it to, and
    whether it has other copies in its family to be split from."""
    found = file_of(view, record_id)
    if found is None:
        return Offer()
    settings = cfg.watch.versions
    snaps = [
        s
        for s in view.find("snapshot", {"source": found.source})
        if not s.data.get("gone") and not s.data.get("deleted")
    ]
    families = versions.Families(
        [_Item(s.data["key"], s.data.get("changed_at"), s.data.get("content_hash", "")) for s in snaps],
        settings,
        found.source,
    )
    top = _top(found.key, settings.archive_folders)
    family = {c.key for c in families.family(found.key)}
    others = [
        Candidate(s.data["key"], PurePosixPath(s.data["key"]).name)
        for s in snaps
        if s.data["key"] != found.key and _top(s.data["key"], settings.archive_folders) == top
    ]
    others.sort(key=lambda c: (c.title.casefold(), c.key))
    grouped = len(family) > 1 or any(
        link.source == found.source and (found.key in link.files or found.digest in link.files)
        for link in settings.same_document
    )
    return Offer(found, others, grouped, sorted(k for k in family if k != found.key))


@dataclass(frozen=True)
class _Item:
    key: str
    changed_at: str | None
    digest: str = ""


def _save(
    ws: Any, cfg: Any, store: Any, changes: dict[str, Any], env: dict[str, str] | None, reset: list[str] | None = None
) -> list[dict[str, Any]]:
    saved = config_screens.save(
        ws,
        cfg,
        store,
        changes=changes,
        reset=reset or [],
        read_fingerprint=config_screens.fingerprint(ws.config_dir),
        env=env,
        allow=KEYS,
    )
    return saved.changes


def _groups(cfg: Any, source: str) -> tuple[list[dict[str, Any]], list[list[str]]]:
    """The entries of `same_document` as written, and the file lists of this folder's among them."""
    entries = [link.model_dump(mode="json") for link in cfg.watch.versions.same_document]
    return entries, [list(e["files"]) for e in entries if e["source"] == source]


def link(
    ws: Any,
    cfg: Any,
    store: Any,
    record_id: str,
    other: str,
    *,
    now: datetime | None = None,
    env: dict[str, str] | None = None,
) -> Changed:
    """Say the file a saved copy came from is the same document as `other` (another file of its folder): the two
    join, and so do the documents their names belong to, now and when later versions are saved."""
    view = store.read()
    found = file_of(view, record_id)
    if found is None:
        raise StoreError("That isn't a file in a watched folder.")
    if other == found.key:
        raise StoreError("Choose a different file.")
    snaps = _snapshots(view, found.source)
    if other not in snaps:
        raise StoreError("That file isn't in the folder any more.")
    entries, groups = _groups(cfg, found.source)
    joined = set(_canonical([found.key, other], snaps))
    rest = []
    for files in groups:
        files = _canonical(files, snaps)
        if joined & set(files):
            joined |= set(files)
        else:
            rest.append(files)
    elsewhere = [e for e in entries if e["source"] != found.source]
    new = [
        *elsewhere,
        *({"source": found.source, "files": f} for f in rest),
        {"source": found.source, "files": sorted(joined)},
    ]
    changes = _save(ws, cfg, store, {SAME: new}, env)
    return Changed(changes, _signal(store, "edited", record_id, f"Same document: {found.key} with {other}", now))


def split(
    ws: Any,
    cfg: Any,
    store: Any,
    record_id: str,
    *,
    now: datetime | None = None,
    closed: str | None = None,
    env: dict[str, str] | None = None,
) -> Changed:
    """Say the file a saved copy came from is not the same document as the others its name puts it with: it stands on
    its own, and leaves any group the person made. `closed` is the change a rule closed as an older version, which
    `reopen` handed in after all: that is the correction, so none is recorded here."""
    view = store.read()
    found = file_of(view, record_id)
    if found is None:
        raise StoreError("That isn't a file in a watched folder.")
    snaps = _snapshots(view, found.source)
    entries, _ = _groups(cfg, found.source)
    mine = set(_canonical([found.key], snaps)) | {found.key, found.digest}
    new = []
    for entry in entries:
        files = _canonical(list(entry["files"]), snaps)
        if entry["source"] == found.source:
            files = [f for f in files if f not in mine]
        if len(files) > 1 or entry["source"] != found.source:
            new.append({"source": entry["source"], "files": files})
    held = _canonical(list(cfg.watch.versions.not_same.get(found.source, [])), snaps)
    apart = sorted({*held, found.digest or found.key})
    changes = _save(ws, cfg, store, {SAME: new, NOT_SAME: {**cfg.watch.versions.not_same, found.source: apart}}, env)
    if closed:
        return Changed(changes)
    return Changed(changes, _signal(store, "edited", record_id, _apart_note(found.key), now))


def reopen(store: Any, cfg: Any, record_id: str, request_id: str, read_version: int) -> None:
    """Hand in after all the change a rule closed as an older version, now that its file stands on its own, and keep
    the correction."""
    from engine import closes

    found = file_of(store.read(), record_id)
    if found is None:
        raise StoreError("That isn't a file in a watched folder.")
    closes.take_closer_look(store, cfg, request_id, read_version, _apart_note(found.key))


def _apart_note(key: str) -> str:
    return f"Not the same document: {key}"


def undo(
    ws: Any, cfg: Any, store: Any, changes: list[dict[str, Any]], env: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Put the settings a choice changed back as they were. Refused for a key that isn't a version setting."""
    if not changes or any(not str(c["key"]).startswith(KEYS) for c in changes):
        raise StoreError("That isn't a choice about versions.")
    put = {c["key"]: c.get("before") for c in changes if not c.get("was_default")}
    reset = [c["key"] for c in changes if c.get("was_default")]
    return _save(ws, cfg, store, {k: v if v is not None else _empty(k) for k, v in put.items()}, env, reset)


def _empty(key: str) -> Any:
    return [] if key == SAME else {}


def _signal(store: Any, kind: str, record: str | list[str], note: str, now: datetime | None) -> str:
    from engine.dispatcher import signal

    return signal(store, kind, [record] if isinstance(record, str) else record, note, now)


# ---- keeping choices on their files --------------------------------------------------------------------------


def _hashed(cfg: Any, snaps_of: Any) -> dict[str, Any]:
    """The choices of the settings with every path of a file in its folder written as that file's hash: the new value of
    each key that would change, else nothing for it."""
    versions_cfg = cfg.watch.versions
    same: list[dict[str, Any]] = []
    for link in versions_cfg.same_document:
        files = _canonical(list(link.files), snaps_of(link.source))
        same.append({"source": link.source, "files": files})
    out: dict[str, Any] = {}
    if same != [link.model_dump(mode="json") for link in versions_cfg.same_document]:
        out[SAME] = same
    for key, held in ((NOT_SAME, versions_cfg.not_same), (CURRENT, versions_cfg.current)):
        now = {source: sorted(set(_canonical(list(names), snaps_of(source)))) for source, names in held.items()}
        if now != {source: sorted(set(names)) for source, names in held.items()}:
            out[key] = now
    return out


def _as_saved(ws: Any, cfg: Any, env: dict[str, str] | None) -> Any:
    """The settings as the files hold them now, so two start-up repairs in a row each build on what the other wrote."""
    from engine.config import ConfigError, load_config

    try:
        return load_config(ws.config_dir, env=env)
    except ConfigError:
        return cfg


def migrate_to_hashes(ws: Any, cfg: Any, store: Any, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Turn the choices an earlier version wrote as paths into the hash of the file at each path, as one change of the
    settings with Undo. A path no file has now stays as it was and still names the file at that path. Nothing changes
    when there is nothing to turn."""
    cfg = _as_saved(ws, cfg, env)
    view = store.read()
    cache: dict[str, dict[str, dict[str, Any]]] = {}

    def snaps_of(source: str) -> dict[str, dict[str, Any]]:
        return cache.setdefault(source, _snapshots(view, source))

    changes = _hashed(cfg, snaps_of)
    return _save(ws, cfg, store, changes, env) if changes else []


def drop_empty_hashes(ws: Any, cfg: Any, store: Any, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Take out of the choices every entry that holds the hash of no text, which an earlier version stored for a
    document, spreadsheet, presentation or PDF and which named every such file of the folder. A group left with one
    file goes. Each question about which copy is current whose answer no choice names any more is opened again, so the
    person is asked again, never shown a wrong pin. One change of the settings with Undo; nothing when there is none."""
    cfg = _as_saved(ws, cfg, env)
    held = cfg.watch.versions
    empty = versions.EMPTY_DIGEST
    changes: dict[str, Any] = {}
    touched: set[str] = set()
    same = []
    for link in held.same_document:
        files = [f for f in link.files if f != empty]
        if len(files) != len(link.files):
            touched.add(link.source)
        if len(files) > 1:
            same.append({"source": link.source, "files": files})
    if same != [link.model_dump(mode="json") for link in held.same_document]:
        changes[SAME] = same
    for key, kept in ((NOT_SAME, held.not_same), (CURRENT, held.current)):
        cleaned = {source: [n for n in names if n != empty] for source, names in kept.items()}
        if cleaned != {source: list(names) for source, names in kept.items()}:
            touched |= {source for source, names in kept.items() if empty in names}
            changes[key] = {source: names for source, names in cleaned.items() if names}
    if not changes:
        return []
    saved = _save(ws, cfg, store, changes, env)
    after = changes.get(CURRENT, {s: list(n) for s, n in held.current.items()})
    view = store.read()
    for source in sorted(touched):
        snaps = _snapshots(view, source)
        pinned = set(after.get(source, ()))
        for question in questions(view, source):
            answer = question.data.get("answer")
            if question.data.get("status") != "answered" or not answer:
                continue
            if answer in pinned or (snaps.get(answer) or {}).get("content_hash") in pinned:
                continue
            reopen_question(store, question.id)
    return saved


def follow_edits(
    ws: Any, cfg: Any, store: Any, source: str, followed: dict[str, str], env: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Keep the choices on a file edited in place: each hash a choice names that is now another hash (`followed`) is
    replaced by it, so the choice still names the file. Best effort: when the settings changed meanwhile it waits for
    the next read."""
    if not followed:
        return []
    versions_cfg = cfg.watch.versions
    change = lambda names: sorted({followed.get(n, n) for n in names})  # noqa: E731
    changes: dict[str, Any] = {}
    same = [
        {
            "source": link.source,
            "files": [followed.get(f, f) for f in link.files] if link.source == source else link.files,
        }
        for link in versions_cfg.same_document
    ]
    if same != [link.model_dump(mode="json") for link in versions_cfg.same_document]:
        changes[SAME] = same
    for key, held in ((NOT_SAME, versions_cfg.not_same), (CURRENT, versions_cfg.current)):
        if source in held and change(held[source]) != sorted(held[source]):
            changes[key] = {**held, source: change(held[source])}
    if not changes:
        return []
    try:
        return _save(ws, cfg, store, changes, env)
    except (config_screens.SettingsConflict, config_screens.SettingsError, StoreError):
        return []


# ---- asking which copy is current -----------------------------------------------------------------------------


def questions(view: Any, source: str) -> list[Any]:
    """The questions about which copy is current that were asked for this folder, of any state."""
    return [
        q
        for q in view.list("question")
        if (q.data.get("resolves") or {}).get("kind") == VERSION_QUESTION and q.data["resolves"].get("source") == source
    ]


def ask(tx: Any, source: str, person: str, family: str, copies: Any, why: str, cfg: Any = None) -> str | None:
    """Ask `person` once which copy is current, naming each copy with the folder it is in. Returns the question's id, or
    None when it was asked before (in any state): the question is never put twice for a family."""
    if any(q.data["resolves"]["family"] == family for q in questions(tx, source)):
        return None
    from engine.sides import word

    files = [c.key for c in copies]
    data = {
        "to": person,
        "title": word(cfg, "versions.ask.title").format(name=_name_of(copies)),
        "text": word(cfg, "versions.ask.text").format(files=", ".join(_shown(cfg, c.key) for c in copies)),
        "kind": "decision",
        "resolves": {"kind": VERSION_QUESTION, "source": source, "family": family, "files": files, "why": why},
    }
    return tx.create("question", data, _ENGINE).id


def _shown(cfg: Any, key: str) -> str:
    """A copy as the question names it: its file name and the folder it is in."""
    from engine.sides import word

    path = PurePosixPath(key)
    folder = str(path.parent) if str(path.parent) not in ("", ".") else ""
    if not folder:
        return word(cfg, "versions.ask.file_at_top").format(name=path.name)
    return word(cfg, "versions.ask.file").format(name=path.name, folder=folder)


def _name_of(copies: Any) -> str:
    """The family's name for the question: the shortest file name among the copies, without its extension."""
    return min((PurePosixPath(c.title).stem for c in copies), key=lambda stem: (len(stem), stem))


def keep_answer(
    ws: Any, cfg: Any, store: Any, question_id: str, key: str, env: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """The person's answer: this file is the current copy. It is kept as the family's current copy, the other copies
    the question named leave the list of current ones, and the question is answered. Returns what changed in the
    settings, for Undo. Refuses a file the question didn't offer."""
    question = store.read().get("question", question_id)
    resolves = (question.data.get("resolves") or {}) if question is not None else {}
    if resolves.get("kind") != VERSION_QUESTION:
        raise StoreError("That isn't a question about which copy is current.")
    if key not in resolves["files"]:
        raise StoreError("Choose one of the copies listed.")
    source = resolves["source"]
    snaps = _snapshots(store.read(), source)
    held = cfg.watch.versions.current
    # The question names its copies by path; the choice names the one picked by its content, and the others leave it.
    offered = {n for f in resolves["files"] for n in (f, snaps.get(f, {}).get("content_hash")) if n}
    chosen = _canonical([key], snaps)[0]
    pins = sorted({*(k for k in _canonical(list(held.get(source, [])), snaps) if k not in offered), chosen})
    changes = _save(ws, cfg, store, {CURRENT: {**held, source: pins}}, env)
    with store.transaction() as tx:
        cur = tx.get("question", question_id)
        tx.update("question", question_id, {"status": "answered", "answer": key}, _PM, read_version=cur.version)
    return changes


def reopen_question(store: Any, question_id: str) -> None:
    """Open a question about which copy is current again, after Undo of its answer."""
    question = store.read().get("question", question_id)
    if question is None or (question.data.get("resolves") or {}).get("kind") != VERSION_QUESTION:
        raise StoreError("That isn't a question about which copy is current.")
    with store.transaction() as tx:
        tx.update(
            "question",
            question_id,
            {"status": "open", "answer": None},
            UNDO,
            read_version=question.version,
        )
