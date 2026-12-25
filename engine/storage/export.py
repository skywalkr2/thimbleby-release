"""The readable export and import.

The export writes every record, the id sequences and the ledger as deterministic JSON under the workspace's `data/`
folder, so it diffs cleanly in git. Import loads an export into an empty database. Exporting, importing and exporting
again gives byte-identical files: that round trip is what makes git history a working recovery path.

A password, a code or an account number a record holds is not in these files: a marker stands in its place, and a load
says how many were left out. Import needs an empty database, so a marker never replaces a value that is there. The
whole-workspace backups and the synced folder's locked copy hold everything.

A folder of records with no ledger (a hand-written starting set) can be imported too: each record gets one ledger
entry per field, as if it had been created by an import.

Long text is written beside the records as plain files, `texts/<hash>.txt`, one per distinct text a version holds, and
loaded back into the workspace's text store on import.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from engine.records import REGISTRY
from engine.state_file import write_whole
from engine.storage.store import Store, Stored, StoreError, WriteContext, dumps, id_number, json_lines

LEDGER_FILE = "ledger.jsonl"
TEXTS_DIR = "texts"
SEQUENCES_FILE = "_sequences.json"
_IMPORT = WriteContext(actor="import", trust="trusted", op="import")

#: One lock for the whole `data/` export, whoever starts it (the schedule, a set-aside, the command line), so two
#: overlapping exports never leave a mix of the two views.
export_lock = threading.RLock()

#: How long one git call of the export may take when the caller names no setting.
GIT_TIMEOUT_SECONDS = 60


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def export_data(store: Store, data_dir: Path, *, with_secrets: bool = False) -> list[Path]:
    """Write the readable export. Returns the files written. One export runs at a time. A password, a code or an
    account number a record holds is left out, with a marker in its place, unless `with_secrets`: the database and the
    backups keep it."""
    with export_lock:
        return _export_data(store, data_dir, with_secrets)


def _export_data(store: Store, data_dir: Path, with_secrets: bool) -> list[Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    view = store.read()
    entries = view.ledger()
    cover = None if with_secrets else _Covered(store, view, entries)
    kinds = sorted(set(view.kinds()) | set(store.plugins.records), key=_kind_order)
    for kind in kinds:
        rows = view.list(kind, include_deleted=True)
        path = data_dir / f"{kind}.json"
        if not rows:
            if path.exists():
                path.unlink()
            continue
        items = [_record_out(cover.record(s) if cover else s) for s in rows]
        path.parent.mkdir(parents=True, exist_ok=True)
        write_whole(path, _json(items))
        written.append(path)
    written += _export_texts(store, view, data_dir / TEXTS_DIR, cover)
    seq = data_dir / SEQUENCES_FILE
    write_whole(seq, _json(view.sequences()))
    written.append(seq)
    ledger = data_dir / LEDGER_FILE
    write_whole(ledger, (dumps(cover.entry(e) if cover else e) + "\n" for e in entries))
    written.append(ledger)
    return written


def import_data(store: Store, data_dir: Path, *, leave_out_unloaded: bool = False) -> int:
    """Load an export (or a fixture folder) into an empty store. Returns the number of records loaded. Records of a kind
    no loaded plugin defines refuse the import, unless `leave_out_unloaded`, which leaves them out: only for a
    throwaway copy made to run an evaluation case, never for a person's data."""
    view = store.read()
    if view.kinds() or view.sequences():
        raise StoreError("import needs an empty database; this one already has records")
    ledger_path = data_dir / LEDGER_FILE
    has_ledger = ledger_path.exists()
    count = 0
    known = store.plugins.records
    unknown = [
        p.relative_to(data_dir).as_posix()[:-5]
        for p in data_dir.rglob("*.json")
        if p.name != SEQUENCES_FILE
        and p.relative_to(data_dir).parts[0] != TEXTS_DIR
        and p.relative_to(data_dir).as_posix()[:-5] not in known
    ]
    if unknown and not leave_out_unloaded:
        raise StoreError("enable the record plugins before importing: " + ", ".join(unknown))
    with store.transaction(notify=False) as tx:
        for kind in sorted(known, key=_kind_order):
            path = data_dir / f"{kind}.json"
            if not path.exists():
                continue
            items = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                raise StoreError(f"{path.name}: expected a list of records")
            for item in items:
                stored = _record_in(kind, item, path.name)
                if has_ledger:
                    tx.restore_record(stored)
                else:
                    tx.create(kind, stored.data, _IMPORT, record_id=stored.id)
                count += 1
        if has_ledger:
            for line in json_lines(ledger_path.read_text(encoding="utf-8")):
                tx.restore_ledger(json.loads(line))
        seq_path = data_dir / SEQUENCES_FILE
        if seq_path.exists():
            for kind, next_value in json.loads(seq_path.read_text(encoding="utf-8")).items():
                tx.set_sequence(kind, int(next_value))
    _import_texts(store, data_dir / TEXTS_DIR)
    return count


class _Covered:
    """The records, the ledger and the long texts as the export shows them, with the marker where a value was
    (`engine/secrets_readable.py`). A long text that changes by it is another file with another hash, so what names it
    or a place in it follows, and the files load back as they are."""

    def __init__(self, store: Store, view: Any, entries: list[dict[str, Any]]):
        from engine import secrets_readable
        from engine.texts import read_text

        digests = {v.data["sha256"] for v in view.list("text_version", include_deleted=True)}
        self.originals = {digest: read_text(store, digest) for digest in digests}
        self.cover = secrets_readable.of(store, view, self.originals.values())
        for entry in entries:
            for value in (entry["before"], entry["after"], entry.get("evidence")):
                self.cover.learn(value, entry["record_id"])
        self.texts = {digest: self.cover.text(text) for digest, text in self.originals.items()}
        changed = {digest: text for digest, text in self.texts.items() if text != self.originals[digest]}
        self.digests = {digest: hashlib.sha256(text.encode()).hexdigest() for digest, text in changed.items()}
        self.of_version = {
            v.id: v.data["sha256"]
            for v in view.list("text_version", include_deleted=True)
            if v.data["sha256"] in self.digests
        }

    def _touches(self, value: Any) -> bool:
        return self.cover.touches(value) or (bool(self.digests) and any(d in dumps(value) for d in self.digests))

    def _value(self, kind: str, record_id: str, name: str | None, value: Any) -> Any:
        if isinstance(value, str) and value in self.digests:
            return self.digests[value]
        return self.cover.field(kind, record_id, name, value)

    def _spans(self, version: str, spans: Any) -> Any:
        text = self.originals[self.of_version[version]]
        places = {at: self.cover.moved(text, at) for s in spans or [] for at in (s["start"], s["end"])}
        return [{**s, "start": places[s["start"]], "end": places[s["end"]]} for s in spans or []]

    def record(self, stored: Stored) -> Stored:
        numbered = (stored.kind, stored.id) in self.cover.unnumbered
        if not numbered and not self.cover.marks_one(stored.kind) and not self._touches(stored.data):
            return stored
        data = {name: self._value(stored.kind, stored.id, name, value) for name, value in stored.data.items()}
        if numbered:
            data["numbers"] = []
        if stored.kind == "text_version" and stored.id in self.of_version:
            data["authorship"] = self._spans(stored.id, stored.data.get("authorship"))
        return Stored(stored.kind, stored.id, stored.version, stored.deleted, data)

    def entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        if entry["field"] == "numbers" and (entry["kind"], entry["record_id"]) in self.cover.unnumbered:
            entry = {**entry, "before": entry["before"] and [], "after": entry["after"] and []}
        kept = self.cover.marks_one(entry["kind"])
        told = [n for n in ("before", "after", "evidence") if (kept and entry.get(n)) or self._touches(entry.get(n))]
        if not told:
            return entry
        kind, record_id = entry["kind"], entry["record_id"]
        field = {"before": entry["field"], "after": entry["field"], "evidence": None}
        out = {**entry, **{n: self._value(kind, record_id, field[n], entry[n]) for n in told}}
        if entry["kind"] == "text_version" and entry["record_id"] in self.of_version and entry["field"] == "authorship":
            for name in ("before", "after"):
                if entry[name]:
                    out[name] = self._spans(entry["record_id"], entry[name])
        return out


def values_left_out(store: Store) -> int:
    """How many places in the loaded records show that a value was left out of the files they came from."""
    from engine.sides import word

    marker, view = word(store.plugins.cfg, "secrets.in_file"), store.read()
    return sum(
        json.dumps(record.data, ensure_ascii=False).count(marker) for kind in view.kinds() for record in view.list(kind)
    )


def _export_texts(store: Store, view: Any, folder: Path, cover: _Covered | None) -> list[Path]:
    """Every distinct text a version holds, as a plain file named by its hash; files no version needs are removed."""
    from engine.texts import read_text

    texts = {v.data["sha256"]: None for v in view.list("text_version", include_deleted=True)}
    if cover is not None:
        texts = {cover.digests.get(digest, digest): text for digest, text in cover.texts.items()}
    wanted = set(texts)
    written = []
    for digest in sorted(wanted):
        path = folder / f"{digest}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = texts[digest]
        write_whole(path, read_text(store, digest) if text is None else text)
        written.append(path)
    if folder.exists():
        for stale in folder.glob("*.txt"):
            if stale.stem not in wanted:
                stale.unlink()
    return written


def _import_texts(store: Store, folder: Path) -> None:
    """Load exported texts into the text store, checking each against the hash it is named by."""
    from engine.texts import store_text

    for path in sorted(folder.glob("*.txt")) if folder.exists() else []:
        if store_text(store, path.read_bytes().decode("utf-8")) != path.stem:
            raise StoreError(f"{TEXTS_DIR}/{path.name} doesn't match its name; it was changed after the export")


#: How the app's own commits run: its own name, and none of the computer's signing or hooks, which may ask for a key,
#: run other programs or refuse the commit.
_GIT_OWN = [
    "-c",
    "user.name=Thimbleby",
    "-c",
    "user.email=thimbleby@localhost",
    "-c",
    "commit.gpgsign=false",
    "-c",
    f"core.hooksPath={os.devnull}",
]


def commit_export(workspace_root: Path, message: str, *, timeout: float = GIT_TIMEOUT_SECONDS) -> bool:
    """Commit config and the export to the workspace's git repository. Returns False when there was nothing to commit
    or the workspace isn't a git repository. Each git call is stopped after `timeout` seconds
    (`subprocess.TimeoutExpired`)."""
    if not (workspace_root / ".git").exists():
        return False
    git = ["git", "-C", str(workspace_root), *_GIT_OWN]
    paths = [name for name in ("config", "data", "plugin-data") if (workspace_root / name).exists()]
    if not paths:
        return False
    with export_lock:
        subprocess.run([*git, "add", "-A", "--", *paths], check=True, capture_output=True, timeout=timeout)
        staged = subprocess.run([*git, "diff", "--cached", "--quiet"], capture_output=True, timeout=timeout)
        if staged.returncode == 0:
            return False
        subprocess.run([*git, "commit", "-q", "-m", message], check=True, capture_output=True, timeout=timeout)
    return True


_GIT_IDENTITY = ["-c", "user.name=Thimbleby", "-c", "user.email=thimbleby@localhost"]


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *_GIT_IDENTITY, *args], check=True, capture_output=True, text=True)
    return done.stdout


def history_problem(workspace_root: Path) -> str | None:
    """Why the workspace's export history can't be rebuilt, or None (including when it keeps no git history). Only the
    workspace's own repository is ever rewritten, and never when it has a remote: a copy elsewhere would still hold
    what was forgotten."""
    if not (workspace_root / ".git").exists():
        return None
    if shutil.which("git") is None:
        return "the workspace keeps its history in git, and git isn't available to rebuild it"
    try:
        remotes = _git(workspace_root, "remote").split()
    except (subprocess.CalledProcessError, OSError):
        return "the workspace's history couldn't be read"
    if remotes:
        return "the workspace's history is copied to another place, which can't be rebuilt from here"
    return None


def rebuild_history(workspace_root: Path, message: str) -> bool:
    """Replace the workspace's git history with a fresh one: one commit holding only the current config, export and
    plugin data, on the branch that was checked out. Every other branch, tag, stash and reflog entry goes, and the
    objects nothing refers to are deleted, so no earlier version of what was forgotten stays readable. Returns False
    when the workspace keeps no git history; raises StoreError when it has a remote (`history_problem`)."""
    why = history_problem(workspace_root)
    if why is not None:
        raise StoreError(why)
    if not (workspace_root / ".git").exists():
        return False
    paths = [name for name in ("config", "data", "plugin-data") if (workspace_root / name).exists()]
    git = lambda *a: _git(workspace_root, *a)  # noqa: E731
    head = (
        subprocess.run(
            ["git", "-C", str(workspace_root), "symbolic-ref", "-q", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        or "refs/heads/main"
    )
    git("read-tree", "--empty")
    if paths:
        git("add", "-A", "--", *paths)
    tree = git("write-tree").strip()
    commit = git("commit-tree", tree, "-m", message).strip()
    for ref in git("for-each-ref", "--format=%(refname)").split():
        git("update-ref", "-d", ref)
    git("symbolic-ref", "HEAD", head)
    git("update-ref", head, commit)
    git("reflog", "expire", "--expire=now", "--all")
    git("gc", "-q", "--prune=now")
    return True


def _kind_order(kind: str) -> tuple[int, str]:
    order = list(REGISTRY)
    return (order.index(kind) if kind in order else len(order), kind)


def _record_out(stored: Stored) -> dict[str, Any]:
    out = {k: v for k, v in stored.data.items() if v not in (None, [], {}) or k == "id"}
    out["_version"] = stored.version
    if stored.deleted:
        out["_deleted"] = True
    return out


def _record_in(kind: str, item: dict[str, Any], where: str) -> Stored:
    if not isinstance(item, dict) or "id" not in item:
        raise StoreError(f"{where}: every record needs an id")
    data = {k: v for k, v in item.items() if not k.startswith("_")}
    if id_number(data["id"]) is None:
        raise StoreError(f"{where}: {data['id']!r} is not a valid id")
    return Stored(kind, data["id"], int(item.get("_version", 1)), bool(item.get("_deleted", False)), data)
