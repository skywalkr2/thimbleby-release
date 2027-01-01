"""The synced folder (design 5.0): the workspace written to a folder that a file-sync service keeps in step.

The folder holds two things:
- a readable layout, one folder per project (a child project's inside its parent's): each record type that declares a
  `layout` written where it says (a Markdown file with front matter and the current long text, a YAML file, or one
  YAML list for a collection), every version of its long text in `.versions/`, the project's sources in `sources/`,
  files the person approved from plugin actions in `outputs/`, working copies in `working/`, files plugins generate
  from their records, and records in no project under `_workspace/`;
- a machine copy in `.cockpit/`: the plain export (records, texts, sequences, ledger), the config, the plugin data and
  the bytes of every file and source, which is what loading the folder reads.

Every file is written beside its target and renamed into place, so a half-written file never syncs, and its hash is
kept in `.cockpit/manifest.json`; `.cockpit/index.json` says what each readable file holds. A readable file whose
content no longer matches what the cockpit wrote was changed outside: it is never overwritten or removed (generated
files aside, which are rebuilt), and the outside-edit pass turns the change into a proposal for the person. The
database and git history never live in the folder, and the workspace may not sit inside it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine import secrets_readable, sync_lock
from engine.secrets_readable import Cover
from engine.state_file import put_in_place, write_whole
from engine.yaml_load import COMPILED_SAFE_LOADER, load_with

MACHINE = ".cockpit"
TEMP_SUFFIX = ".thimbleby-tmp"
WORKSPACE = "_workspace"
MANIFEST = f"{MACHINE}/manifest.json"
INDEX = f"{MACHINE}/index.json"
VERSIONS = ".versions"
RESERVED = {MACHINE.casefold(), WORKSPACE.casefold()}
#: Folders the core writes in each project's folder; a layout may not start with one.
CORE_FOLDERS = {"sources", "outputs", "working"}

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?(?::([^{}]*))?\}")
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
#: path: (mtime_ns, size, sha256, hashed_at_ns), so unchanged files aren't read again
_HASHES: dict[str, tuple[int, int, str, int]] = {}
#: A file system stamps modification times coarsely: an edit within this many nanoseconds of the stamp can keep the
#: same size and the same stamp, so a hash recorded that soon after the stamp is never trusted.
COARSE_TICK_NS = 2_000_000_000


@dataclass
class SyncResult:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed_outside: list[str] = field(default_factory=list)  # readable files edited outside, left as they are
    removed_outside: list[str] = field(default_factory=list)  # sources, outputs and working copies deleted outside
    rebuilt: list[str] = field(default_factory=list)  # generated files changed outside and written again


@dataclass(frozen=True)
class Entry:
    """What one readable file holds. `part`: record (Markdown: fields and one long text), fields (YAML), text (one
    long text field), collection (a YAML list of records), history, source, output, working, derived."""

    part: str
    kind: str | None = None
    id: str | None = None
    field: str | None = None
    version: int | None = None  # the long text version written
    record_version: int | None = None
    records: tuple[tuple[str, int], ...] = ()  # a collection's (id, version) pairs


@dataclass(frozen=True)
class Blob:
    """A file to copy into the folder from local disk, named by its hash."""

    digest: str
    path: Path = field(compare=False)


# ---- layout ----------------------------------------------------------------------------------------------------------


def check_layout(template: str, model: Any, models: dict[str, Any] | None = None) -> None:
    """Refuse a layout template that isn't a relative path made of the record's own fields (or, one level deep, the
    fields of a record it refers to), and a collection that can't be one."""
    from engine.records import path_field, ref_fields
    from engine.texts import long_text_fields

    if not isinstance(template, str) or not template.strip():
        raise ValueError("a layout is a path like plan/chapters/{order:02}-{slug}")
    if template.startswith(("/", "\\")) or "\\" in template or re.match(r"^[A-Za-z]:", template):
        raise ValueError(f"layout {template!r} must be a relative path with / between folders")
    parts = template.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"layout {template!r} has an empty, '.' or '..' part")
    if parts[0].casefold() in RESERVED | CORE_FOLDERS or any(p.startswith(".") for p in parts):
        raise ValueError(f"layout {template!r} uses a name the core keeps for itself")
    if re.search(r"\.(md|ya?ml|txt|json)$", template, re.I):
        raise ValueError(f"layout {template!r} names an extension; the core adds it")
    fields = set(getattr(model, "model_fields", {}))
    refs = {path: target for path, target in ref_fields(model) if path == path_field(path)}
    for name, sub, _spec in _PLACEHOLDER.findall(template):
        if name not in fields:
            raise ValueError(f"layout {template!r} names {name}, which isn't a field of {model.record_kind}")
        if sub:
            target = refs.get(name)
            target_model = (models or {}).get(target) if target else None
            if target is None:
                raise ValueError(f"layout {template!r}: {name} isn't a reference to one record")
            if target_model is not None and sub not in target_model.model_fields:
                raise ValueError(f"layout {template!r}: {target} has no field {sub}")
    if _PLACEHOLDER.sub("", template).count("{") or _PLACEHOLDER.sub("", template).count("}"):
        raise ValueError(f"layout {template!r} has a brace that isn't a {{field}}")
    if getattr(model, "layout_collection", False):
        if long_text_fields(model):
            raise ValueError(f"{model.record_kind} has long text, so it can't be a collection")
        sort = getattr(model, "layout_sort", None)
        if sort is not None and sort not in fields:
            raise ValueError(f"layout_sort names {sort}, which isn't a field of {model.record_kind}")
    via = getattr(model, "layout_project", None)
    if via is not None and via not in refs:
        raise ValueError(f"layout_project names {via}, which isn't a reference to one record")


def check_derived_path(path: str) -> None:
    """Refuse a generated file's path that isn't a relative file path with an extension."""
    if not isinstance(path, str) or not re.fullmatch(r"[^/\\{}]+(/[^/\\{}]+)*\.[a-z0-9]{1,8}", path):
        raise ValueError(f"a generated file's path is relative with an extension, like views/overview.md: {path!r}")
    parts = path.split("/")
    if any(p in (".", "..") or p.startswith(".") for p in parts) or parts[0].casefold() in RESERVED | CORE_FOLDERS:
        raise ValueError(f"{path!r} uses a name the core keeps for itself")


def safe_name(text: str, fallback: str) -> str:
    """One folder or file name that works on every common file system and sync service."""
    name = " ".join(_UNSAFE.sub("-", str(text)).split()).strip(" .")[:100].strip(" .")
    if not name:
        return fallback
    if name.split(".")[0].casefold() in _WINDOWS_NAMES:
        name = "_" + name
    return name


def _as_is(text: str) -> str:
    return text


def render(
    template: str,
    record: Any,
    view: Any = None,
    models: dict[str, Any] | None = None,
    shown: Callable[[str], str] = _as_is,
) -> str:
    """A layout template filled from a record (and, for `{ref.field}`, the record it refers to, found with `view` and
    the record `models`): each value made safe as a name, a missing one replaced by the id. `shown` is what a readable
    name shows for a text (`secrets_readable.Cover.text`)."""
    from engine.records import ref_fields

    def value(match: re.Match[str]) -> str:
        name, sub, spec = match.group(1), match.group(2), match.group(3) or ""
        raw = record.id if name == "id" else record.data.get(name)
        if sub and raw is not None:
            model = (models or {}).get(record.kind)
            kind = dict(ref_fields(model)).get(name) if model is not None else None
            other = view.get(kind, raw) if view is not None and kind else None
            raw = (other.id if sub == "id" else other.data.get(sub)) if other is not None else None
        if raw is None or raw == "":
            return safe_name(record.id, record.id)
        try:
            text = format(raw, spec)
        except (TypeError, ValueError):
            text = str(raw)
        return safe_name(shown(text), record.id)

    return _PLACEHOLDER.sub(value, template)


def _yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)


def _without_dates(base: type) -> type:
    """`base` reading YAML the way it was written: dates and times stay text, as the records hold them."""
    loader = type("_NoDates", (base,), {})
    loader.yaml_implicit_resolvers = {
        key: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
        for key, resolvers in base.yaml_implicit_resolvers.items()
    }
    return loader


_NoDates = _without_dates(yaml.SafeLoader)
_FastNoDates = _without_dates(COMPILED_SAFE_LOADER) if COMPILED_SAFE_LOADER is not None else None


def read_yaml(text: str) -> Any:
    return load_with(text, _FastNoDates, _NoDates)


def _fields(record: Any, model: Any, skip: set[str], cover: Cover) -> dict[str, Any]:
    """The fields a readable file shows, without a source's own words, a password or a code (they stay in the locked
    copy)."""
    out: dict[str, Any] = {"id": record.id}
    for name in getattr(model, "model_fields", {}):
        if name == "id" or name in skip:
            continue
        value = cover.field(record.kind, record.id, name, sync_lock.readable_value(name, record.data.get(name)))
        if value in (None, [], {}, ""):
            continue
        out[name] = value
    return out


class _Names:
    """Taken paths, compared without case (as Windows and macOS do), so two records never share a file."""

    def __init__(self) -> None:
        self.taken: set[str] = set()

    def claim(self, path: str, record_id: str) -> str:
        if path.casefold() not in self.taken:
            self.taken.add(path.casefold())
            return path
        head, _, last = path.rpartition("/")
        stem, dot, ext = last.rpartition(".") if "." in last else (last, "", "")
        named = f"{stem} ({record_id}){dot}{ext}"
        unique = f"{head}/{named}" if head else named
        self.taken.add(unique.casefold())
        return unique


def project_folders(view: Any, shown: Callable[[str], str] = _as_is) -> dict[str, str]:
    """{project id: its folder in the synced folder}: named after the project, inside its parent's folder."""
    projects = {p.id: p for p in view.list("project")}
    folders: dict[str, str] = {}
    names = _Names()
    for reserved in RESERVED:
        names.taken.add(reserved)

    def folder(project_id: str, depth: int = 0) -> str:
        if project_id in folders:
            return folders[project_id]
        project = projects[project_id]
        parent = project.data.get("parent")
        base = folder(parent, depth + 1) + "/" if parent in projects and depth < 50 else ""
        folders[project_id] = names.claim(base + safe_name(shown(project.data.get("name", "")), project.id), project.id)
        return folders[project_id]

    for project_id in sorted(projects, key=_id_order):
        folder(project_id)
    return folders


def _id_order(record_id: str) -> tuple[int, str]:
    digits = record_id.rpartition("-")[2]
    return (int(digits) if digits.isdigit() else 0, record_id)


def readable_files(store: Any, view: Any) -> tuple[dict[str, bytes | Blob], dict[str, Entry]]:
    """The readable layout: {path in the folder: content} and {path: what it holds}."""
    from engine.placement import project_for
    from engine.texts import long_text_fields, read_text

    files: dict[str, bytes | Blob] = {}
    index: dict[str, Entry] = {}
    texts = [read_text(store, v.data["sha256"]) for v in view.list("text_version")]
    cover = secrets_readable.of(store, view, texts)
    folders = project_folders(view, cover.text)
    project_model = store.plugins.records["project"]
    for project in view.list("project"):
        rel = f"{folders[project.id]}/project.yaml"
        files[rel] = _yaml(_fields(project, project_model, set(), cover)).encode()
        index[rel] = Entry("fields", "project", project.id, record_version=project.version)
    names = _Names()
    for path in files:
        names.taken.add(path.casefold())

    def base_of(record: Any) -> str:
        project = project_for(store.plugins, view, record)
        return folders.get(project, WORKSPACE) if project else WORKSPACE

    models = {k: m for k, m in store.plugins.records.items() if getattr(m, "layout", None) and k != "project"}
    for kind in sorted(models):
        model = models[kind]
        records = sorted(view.list(kind), key=lambda r: _id_order(r.id))
        if getattr(model, "layout_collection", False):
            _collection_files(store.plugins.records, model, records, base_of, view, names, files, index, cover)
            continue
        texts = long_text_fields(model)
        for record in records:
            rendered = render(model.layout, record, view, store.plugins.records, cover.text)
            path = names.claim(f"{base_of(record)}/{rendered}", record.id)
            _record_files(store, view, record, model, texts, path, files, index, cover)
    _file_copies(store, view, folders, names, files, index, cover)
    _derived_files(store, view, folders, names, files, index, cover)
    return files, index


def _collection_files(
    models: dict[str, Any],
    model: Any,
    records: list[Any],
    base_of: Any,
    view: Any,
    names: _Names,
    files: dict[str, bytes | Blob],
    index: dict[str, Entry],
    cover: Cover,
) -> None:
    groups: dict[str, list[Any]] = {}
    for record in records:
        groups.setdefault(f"{base_of(record)}/{render(model.layout, record, view, models, cover.text)}", []).append(
            record
        )
    sort = getattr(model, "layout_sort", None)

    def order(record: Any) -> tuple[Any, ...]:
        value = record.data.get(sort)
        if value is None:
            return (2, 0, "", _id_order(record.id))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return (0, value, "", _id_order(record.id))
        return (1, 0, str(value), _id_order(record.id))

    for path, members in groups.items():
        if sort:
            members.sort(key=order)
        rel = names.claim(path, members[0].id) + ".yaml"
        files[rel] = _yaml([_fields(r, model, set(), cover) for r in members]).encode()
        index[rel] = Entry("collection", model.record_kind, records=tuple((r.id, r.version) for r in members))


def _record_files(
    store: Any,
    view: Any,
    record: Any,
    model: Any,
    texts: dict[str, str],
    path: str,
    files: dict[str, bytes | Blob],
    index: dict[str, Entry],
    cover: Cover,
) -> None:
    from engine.texts import current, read_text, versions

    fields = _fields(record, model, set(texts), cover)
    head, _, name = path.rpartition("/")
    if not texts:
        files[f"{path}.yaml"] = _yaml(fields).encode()
        index[f"{path}.yaml"] = Entry("fields", record.kind, record.id, record_version=record.version)
        return
    single = len(texts) == 1
    if not single:
        files[f"{path}/record.yaml"] = _yaml(fields).encode()
        index[f"{path}/record.yaml"] = Entry("fields", record.kind, record.id, record_version=record.version)
    for text_field, fmt in texts.items():
        now = current(view, record.kind, record.id, text_field)
        text = cover.text(read_text(store, now.data["sha256"])) if now else ""
        number = now.data["number"] if now else None
        if single:
            rel = f"{path}.md"
            files[rel] = ("---\n" + _yaml(fields) + "---\n\n" + text).encode()
            index[rel] = Entry("record", record.kind, record.id, text_field, number, record.version)
            history = f"{head}/{VERSIONS}/{name}" if head else f"{VERSIONS}/{name}"
        else:
            rel = f"{path}/{text_field}{_extension(fmt)}"
            files[rel] = text.encode()
            index[rel] = Entry("text", record.kind, record.id, text_field, number, record.version)
            history = f"{path}/{VERSIONS}/{text_field}"
        listed = []
        for version in versions(view, record.kind, record.id, text_field):
            rel = f"{history}/v{version.data['number']}{_extension(fmt)}"
            files[rel] = cover.text(read_text(store, version.data["sha256"])).encode()
            index[rel] = Entry("history", record.kind, record.id, text_field, version.data["number"])
            listed.append(_version_entry(version, cover, store))
        if listed:
            files[f"{history}/versions.yaml"] = _yaml(listed).encode()
            index[f"{history}/versions.yaml"] = Entry("history", record.kind, record.id, text_field)


def _extension(fmt: str) -> str:
    return ".txt" if fmt == "plain" else ".md"


def _version_entry(version: Any, cover: Cover, store: Any) -> dict[str, Any]:
    from engine.texts import read_text

    data = version.data
    spans = [{k: s[k] for k in ("start", "end", "kind")} for s in data.get("authorship") or []]
    text = read_text(store, data["sha256"]) if spans else ""
    if spans and cover.held(text):  # the places are those of the text as its file shows it
        spans = [{**s, "start": cover.moved(text, s["start"]), "end": cover.moved(text, s["end"])} for s in spans]
    words: dict[str, int] = {}
    for span in data.get("authorship") or []:
        words[span["kind"]] = words.get(span["kind"], 0) + int(span.get("words", 0))
    entry = {
        "number": data["number"],
        "status": data["status"],
        "source": data["source"],
        "base": data.get("base"),
        "note": cover.value(data.get("note")),
        "created_at": str(data["created_at"]),
        "words": words,
        "authorship": spans,
        "unmapped": cover.value(data.get("unmapped")),
        "questions": cover.value(data.get("questions")),
    }
    return {k: v for k, v in entry.items() if v not in (None, [], {})}


def _file_copies(
    store: Any,
    view: Any,
    folders: dict[str, str],
    names: _Names,
    files: dict[str, bytes | Blob],
    index: dict[str, Entry],
    cover: Cover,
) -> None:
    """Sources (texts handed in, files the person added) in `sources/`, files the person approved from actions in
    `outputs/` (the newest of each), working copies that are out in `working/`."""
    from engine.files import blob_path

    def base(project: str | None) -> str:
        return folders.get(project, WORKSPACE) if project else WORKSPACE

    sources_dir = store.path.parent / "sources"
    for source in sorted(view.list("source"), key=lambda r: _id_order(r.id)):
        text = sources_dir / f"{source.data['content_hash']}.txt"
        if not text.is_file():
            continue
        projects = [p for p in source.data.get("projects") or [] if p in folders]
        name = safe_name(cover.text(source.data.get("title") or source.id), source.id) + ".txt"
        rel = names.claim(f"{base(projects[0] if projects else None)}/sources/{name}", source.id)
        files[rel] = Blob(_file_digest(text), text)
        index[rel] = Entry("source", "source", source.id)
    copies = [c for c in view.list("working_copy")]
    working_files = {c.data["file"] for c in copies} | {c.data.get("returned_file") for c in copies}
    every = view.list("file")
    replaced = {f.data.get("replaces") for f in every if f.data.get("replaces")}
    for item in sorted(every, key=lambda r: _id_order(r.id)):
        if item.id in working_files:
            continue
        if item.data.get("origin") == "tool" and item.id in replaced:
            continue
        folder = "sources" if item.data.get("origin") == "upload" else "outputs"
        name = safe_name(cover.text(item.data["name"]), item.id)
        rel = names.claim(f"{base(item.data.get('project'))}/{folder}/{name}", item.id)
        files[rel] = Blob(item.data["sha256"], blob_path(store, item.data["sha256"]))
        index[rel] = Entry(folder[:-1], "file", item.id)
    for copy in sorted(copies, key=lambda r: _id_order(r.id)):
        if copy.data["status"] == "dropped":
            continue
        handed = view.get("file", copy.data["file"])
        owner = view.get(copy.data["owner_kind"], copy.data["owner_id"])
        if handed is None or owner is None:
            continue
        from engine.placement import project_for

        owner_project = project_for(store.plugins, view, owner)
        rel = names.claim(
            f"{base(owner_project)}/working/{safe_name(cover.text(handed.data['name']), copy.id)}", copy.id
        )
        files[rel] = Blob(handed.data["sha256"], blob_path(store, handed.data["sha256"]))
        index[rel] = Entry("working", "working_copy", copy.id)


def _derived_files(
    store: Any,
    view: Any,
    folders: dict[str, str],
    names: _Names,
    files: dict[str, bytes | Blob],
    index: dict[str, Entry],
    cover: Cover,
) -> None:
    """Files plugins generate from their records, per project that has records of the kinds they depend on."""
    from engine.plugin_api import ReadView

    in_project: dict[str, set[str]] = {}
    for kind in {k for r in store.plugins.registrars.values() for d in r.derived_files.values() for k in d.depends_on}:
        for record in view.list(kind):
            project = record.id if kind == "project" else record.data.get("project")
            if isinstance(project, str):
                in_project.setdefault(project, set()).add(kind)
    for plugin, registrar in sorted(store.plugins.registrars.items()):
        if not store.plugins.active(plugin):
            continue
        for name, derived in sorted(registrar.derived_files.items()):
            for project_id, folder in sorted(folders.items()):
                if not in_project.get(project_id, set()) & set(derived.depends_on):
                    continue
                project = view.get("project", project_id)
                reader = store.plugins._with_files(ReadView(view, plugin))
                try:
                    text = derived.render(project, reader, registrar.config.model_copy(deep=True))
                except Exception as err:
                    store.plugins.disable(plugin, f"generated file {name} failed: {err}")
                    break
                if text is None:
                    continue
                if not isinstance(text, str):
                    store.plugins.disable(plugin, f"generated file {name} returned something other than text")
                    break
                rel = names.claim(f"{folder}/{derived.path}", project_id)
                files[rel] = cover.text(text).encode()
                index[rel] = Entry("derived", name, project_id)


# ---- machine copy ----------------------------------------------------------------------------------------------------


def machine_files(store: Any, ws: Any) -> dict[str, bytes | Blob]:
    """The plain export, the config, the plugin data and the bytes of every file and source, under `.cockpit/`: what
    loading the folder reads."""
    from engine.files import blob_path
    from engine.storage.export import export_data

    files: dict[str, bytes | Blob] = {}
    with tempfile.TemporaryDirectory(prefix="thimbleby-sync-") as tmp:
        export_data(store, Path(tmp), with_secrets=True)  # this copy is locked, and it is what a load reads
        for path in sorted(Path(tmp).rglob("*")):
            if path.is_file():
                files[f"{MACHINE}/export/{path.relative_to(tmp).as_posix()}"] = path.read_bytes()
    for name, root in (("config", ws.config_dir), ("plugin-data", ws.root / "plugin-data")):
        if root.is_dir():
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    files[f"{MACHINE}/{name}/{path.relative_to(root).as_posix()}"] = path.read_bytes()
    view = store.read()
    for item in view.list("file", include_deleted=True):
        if not item.data["sha256"]:
            continue  # a forgotten file keeps no bytes
        blob = blob_path(store, item.data["sha256"])
        if blob.is_file():
            files[f"{MACHINE}/files/{item.data['sha256']}"] = Blob(item.data["sha256"], blob)
    for source in view.list("source", include_deleted=True):
        text = store.path.parent / "sources" / f"{source.data['content_hash']}.txt"
        if text.is_file():
            files[f"{MACHINE}/sources/{text.name}"] = Blob(_file_digest(text), text)
    return files


def restore_bytes(
    root: Path, files: dict[str, Path], sources: dict[str, Path], digests: dict[str, str] | None = None
) -> None:
    """Put loaded file bytes and source texts where the workspace at `root` keeps them. Each is copied beside its place
    first, and the copy itself is checked: a file against the hash it is named by, a source against the one `digests`
    gives for it. Only when every copy is right does the first take its place. One the workspace already has whole,
    told by reading it, stays as it is, whatever the folder holds under its name (S-2874)."""
    from engine.files import blob_path_in

    saved: list[tuple[Path, Path]] = []

    def save(path: Path, target: Path, digest: str | None, named: str) -> None:
        if target.is_file() and _hash_file(target) == target.name.removesuffix(".txt"):
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        saving = target.with_name(f".{target.name}.loading")
        saved.append((saving, target))
        shutil.copyfile(path, saving)
        if digest is not None and _hash_file(saving) != digest:
            raise ValueError(f"{named} doesn't match its name or changed while it was read. Nothing was loaded.")

    for name in files:
        sync_lock.check_file_name(name)
    for name in sources:
        sync_lock.check_source_name(name)
    try:
        for name, path in files.items():
            save(path, blob_path_in(root, name), name, f"{MACHINE}/files/{name}")
        for name, path in sources.items():
            save(path, root / "sources" / name, (digests or {}).get(name), f"{MACHINE}/sources/{name}")
        for saving, target in saved:
            put_in_place(saving, target)
    finally:
        for saving, _ in saved:
            saving.unlink(missing_ok=True)


# ---- writing ---------------------------------------------------------------------------------------------------------


def placement_problem(ws: Any, cfg: Any) -> str | None:
    """Why the configured synced folder may never be used with this workspace (start-up refuses), or None."""
    raw = cfg.storage.sync.folder.strip()
    if not raw:
        return None
    folder = Path(raw).expanduser()
    if not folder.is_absolute():
        return f"the synced folder {raw} must be a full path"
    folder, root = folder.resolve(), ws.root.resolve()
    if folder == root or root.is_relative_to(folder):
        return "the workspace is inside the synced folder; keep it on this computer's own disk"
    if folder.is_relative_to(root):
        return "the synced folder is inside the workspace; choose a folder outside it"
    return None


def folder_problem(ws: Any, cfg: Any) -> str | None:
    """Why the configured synced folder can't be written now, or None. Off (no folder) is never a problem."""
    placed = placement_problem(ws, cfg)
    if placed or not cfg.storage.sync.folder.strip():
        return placed
    folder = Path(cfg.storage.sync.folder).expanduser().resolve()
    if not folder.is_dir():
        return f"the synced folder {folder} isn't there (is the drive or sync service connected?)"
    if (folder / "config" / "workspace.yaml").is_file():
        # Another workspace's folder: its own private files would read as a sync service's conflict copies, and
        # writing there would mix this workspace's copy into that one.
        return f"the synced folder {folder} is another workspace's own folder; choose an empty folder for syncing"
    try:
        sync_lock.sealer_for(folder, cfg)
    except sync_lock.LockError as err:
        return str(err)
    return None


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    """A file's hash, read again only when its size or modification time changed."""
    stat = path.stat()
    key = str(path)
    cached = _HASHES.get(key)
    if (
        cached
        and cached[0] == stat.st_mtime_ns
        and cached[1] == stat.st_size
        and stat.st_mtime_ns + COARSE_TICK_NS < cached[3]
    ):
        return cached[2]
    hexdigest = _hash_file(path)
    _HASHES[key] = (stat.st_mtime_ns, stat.st_size, hexdigest, time.time_ns())
    return hexdigest


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _before_replace(path: Path) -> None:
    """A seam between the temporary file being complete and it replacing the file; does nothing."""


def _write_atomic(
    path: Path, data: bytes | Blob, *, expect: str | None = None, seal: tuple[Any, str] | None = None
) -> bool:
    """Replace `path` with `data`. When `expect` is given, the file's hash is read again, uncached, just before the
    replacement, and a file that no longer has it is left alone (False): it was edited after the pass compared it.
    With `seal` (a key and the file's name in the folder) the bytes are sealed as they are written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}{TEMP_SUFFIX}")
    if seal is not None:
        sealer, name = seal
        if isinstance(data, Blob):
            sealer.seal(data.path, tmp, name)
        else:
            with open(tmp, "wb") as fh:
                fh.write(sealer.seal_bytes(data, name))
                fh.flush()
                os.fsync(fh.fileno())
    elif isinstance(data, Blob):
        shutil.copyfile(data.path, tmp)
    else:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    _before_replace(path)
    if expect is not None:
        try:
            now = _hash_file(path)
        except OSError:
            now = None
        if now != expect:
            tmp.unlink(missing_ok=True)
            return False
    put_in_place(tmp, path)
    return True


def _prune(folder: Path, start: Path) -> None:
    folder, current = folder.resolve(), start.resolve()
    while current != folder and current.is_relative_to(folder):
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def read_manifest(folder: Path) -> dict[str, str]:
    """The folder's own list of its files with their hashes; empty when it isn't there or can't be read."""
    try:
        listed = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    whole = isinstance(listed, dict) and all(isinstance(digest, str) for digest in listed.values())
    return listed if whole else {}


def read_index(folder: Path) -> dict[str, Entry]:
    try:
        raw = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    index = {}
    for rel, data in raw.items():
        data["records"] = tuple(tuple(r) for r in data.get("records", ()))
        index[rel] = Entry(**data)
    return index


def file_digest(path: Path) -> str:
    return _file_digest(path)


class NewerThere(ValueError):
    """The folder holds, or is still receiving, another computer's newer copy: nothing of it may be written over."""


def write_folder(
    store: Any,
    ws: Any,
    cfg: Any,
    *,
    may_overwrite: set[str] | frozenset[str] = frozenset(),
    replace_theirs: bool = False,
) -> SyncResult:
    """Bring the synced folder up to date. `may_overwrite` names readable files changed outside whose change the
    person has dealt with, so they are written again. Raises ValueError when the folder can't be used, and NewerThere
    when another computer's copy in it goes on past this one, unless the person chose this one (`replace_theirs`)."""
    problem = folder_problem(ws, cfg)
    if problem:
        raise ValueError(problem)
    folder = Path(cfg.storage.sync.folder).expanduser().resolve()
    with store.snapshot() as view:
        readable, index = readable_files(store, view)
        wanted = {**readable, **machine_files(store, ws)}
    try:
        sealer = sync_lock.sealer_for(folder, cfg, create=True)
    except sync_lock.LockError as err:
        raise ValueError(str(err)) from None
    salt = sync_lock.salt_of(folder)
    known = sync_lock.read_known(ws.private_dir, salt)
    sealed_now: dict[str, str] = {}
    manifest = read_manifest(folder)
    if not replace_theirs:
        _refuse_newer(ws, folder, sealer, wanted, manifest)
    _remember(ws, folder, writing=_to_write(wanted, manifest, known if sealer is not None else manifest))
    result = SyncResult()
    for rel in sorted(wanted):
        data, path = wanted[rel], folder / rel
        digest = data.digest if isinstance(data, Blob) else _digest(data)
        entry = index.get(rel)
        locked = sealer is not None and sync_lock.is_locked(rel, entry.part if entry else None)
        expect = None
        if locked:
            if path.is_file():
                found = _file_digest(path)
                if manifest.get(rel) == found and known.get(rel) == digest:
                    sealed_now[rel] = digest  # unchanged: sealing again would give new bytes for the same content
                    continue
                if manifest.get(rel) == found:
                    expect = found
            elif rel in manifest and entry is not None and entry.part == "source":
                result.removed_outside.append(rel)
                continue
        elif path.is_file():
            found = _file_digest(path)
            if found == digest:
                manifest[rel] = digest
                continue
            outside = manifest.get(rel) != found
            if outside and entry is not None and entry.part == "derived":
                result.rebuilt.append(rel)
            elif outside and not rel.startswith(MACHINE + "/") and rel not in may_overwrite:
                result.changed_outside.append(rel)
                continue
            if not outside:
                expect = found
        elif rel in manifest and entry is not None and entry.part in ("source", "output", "working"):
            result.removed_outside.append(rel)
            continue
        written = _write_atomic(path, data, expect=expect, seal=(sealer, rel) if locked else None)
        _HASHES.pop(str(path), None)
        if not written:
            result.changed_outside.append(rel)
            continue
        if locked:
            manifest[rel] = _file_digest(path)
            sealed_now[rel] = digest
        else:
            manifest[rel] = digest
        result.written.append(rel)
    for rel in sorted(set(manifest) - set(wanted)):
        try:
            path = sync_lock.confined(folder, rel)
        except sync_lock.UnsafeName:
            # The folder's plain manifest names a file outside it: never touched, dropped and reported.
            del manifest[rel]
            result.changed_outside.append(rel)
            continue
        if not path.is_file():
            del manifest[rel]
        elif _file_digest(path) == manifest[rel]:
            path.unlink()
            _HASHES.pop(str(path), None)
            del manifest[rel]
            result.removed.append(rel)
            _prune(folder, path.parent)
        else:
            result.changed_outside.append(rel)
    index_json = {rel: {k: v for k, v in asdict(e).items() if v not in (None, ())} for rel, e in sorted(index.items())}
    _write_atomic(folder / INDEX, (json.dumps(index_json, sort_keys=True, indent=1) + "\n").encode())
    _write_atomic(folder / MANIFEST, (json.dumps(manifest, sort_keys=True, indent=1) + "\n").encode())
    if sealer is not None:
        sync_lock.write_known(ws.private_dir, salt, sealed_now)
    _remember(ws, folder, writing=None)
    if (folder / LEDGER).is_file():
        _OWN_HISTORY[str(folder / LEDGER)] = _file_digest(folder / LEDGER)
    return result


def _to_write(wanted: dict[str, bytes | Blob], manifest: dict[str, str], last: dict[str, str]) -> dict[str, str]:
    """The folder's records a write is about to change, with the hash of what each will hold (`last`: what they held
    when this computer last wrote them)."""
    export = f"{MACHINE}/export/"
    changed = {}
    for rel, data in wanted.items():
        digest = data.digest if isinstance(data, Blob) else _digest(data)
        if rel.startswith(export) and last.get(rel) != digest:
            changed[rel] = digest
    return {**changed, **{rel: GONE for rel in manifest if rel.startswith(export) and rel not in wanted}}


def _refuse_newer(
    ws: Any, folder: Path, sealer: Any, wanted: dict[str, bytes | Blob], manifest: dict[str, str]
) -> None:
    """Raise NewerThere when the folder holds another computer's newer copy or part of one. A sync service brings its
    files in any order, so each is looked at on its own: the lease, the history, and any record file that is neither
    what the folder's list says nor what this computer writes. Only files this computer was itself still writing may
    differ like that."""
    from engine.handover import compare, more_is_coming
    from engine.legacy_names import OLD_TEMP_SUFFIX

    path = folder / LEDGER
    # Read only when it isn't the very file this computer last wrote or knew: after a year it is a long one.
    if path.is_file() and _OWN_HISTORY.get(str(path)) != _file_digest(path):
        mine, theirs = _history(wanted[LEDGER]), _history_there(path, sealer, manifest)
        known = theirs is None or mine[: len(theirs)] == theirs
        if not known and compare(mine, theirs or []) not in ("same", "newer_here"):
            raise NewerThere("its history goes on past this one")
    # Counted against the history that is there, not this computer's own, which may hold as many entries of its own.
    if more_is_coming(ws, folder, lambda: _count_there(path, sealer, manifest, wanted)):
        raise NewerThere("its lease says it holds more")
    for path in sorted((folder / MACHINE / "export").rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if not path.is_file() or path.name.endswith((TEMP_SUFFIX, OLD_TEMP_SUFFIX)):
            continue
        found, data = _file_digest(path), wanted.get(rel)
        ours = data is not None and found == (data.digest if isinstance(data, Blob) else _digest(data))
        if (data is not None or rel in manifest) and manifest.get(rel) != found and not ours:
            if _was_writing(ws, folder, rel, path, sealer):
                continue
            raise NewerThere(f"{rel} is not what its list says")


def _count_there(path: Path, sealer: Any, manifest: dict[str, str], wanted: dict[str, bytes | Blob]) -> int:
    """How many entries of the folder's history this computer has: none when it isn't there, and its own count for one
    it can't open (that is told when the folder is opened)."""
    if not path.is_file():
        return 0
    mine, there = len(_history(wanted[LEDGER])), _history_there(path, sealer, manifest)
    return mine if there is None else min(mine, len(there))


def _was_writing(ws: Any, folder: Path, rel: str, path: Path, sealer: Any) -> bool:
    """Whether what stands at `path` (or that nothing does) is from a write this computer was cut off in: its mark
    names the file with what it was putting there. A mark from before it named files answers for all of them."""
    mark = _mark(ws, folder)
    if mark is None:
        return False
    files = mark.get("files")
    if not isinstance(files, dict):
        return True
    wrote = files.get(rel) or []
    if not path.is_file():
        return GONE in wrote
    raw = path.read_bytes()
    try:
        if sealer is not None:
            raw = sealer.open_bytes(raw, rel)
    except (sync_lock.LockError, sync_lock.BackupDamaged):
        return False
    return _digest(raw) in wrote


def left_by_own_write(ws: Any, folder: Path, sealer: Any, manifest: dict[str, str]) -> bool:
    """Whether every one of the folder's records that isn't what its list says is from a write this computer was cut
    off in."""
    export = f"{MACHINE}/export/"
    names = {rel for rel in manifest if rel.startswith(export)}
    for path in (folder / MACHINE / "export").rglob("*"):
        if path.is_file() and not path.name.endswith(TEMP_SUFFIX):
            names.add(path.relative_to(folder).as_posix())
    for rel in sorted(names):
        path = sync_lock.confined(folder, rel)
        if path.is_file() and _file_digest(path) == manifest.get(rel):
            continue
        if not _was_writing(ws, folder, rel, path, sealer):
            return False
    return True


def _history(data: bytes | Blob) -> list[str]:
    from engine.storage.store import json_lines

    raw = data.path.read_bytes() if isinstance(data, Blob) else data
    return json_lines(raw.decode("utf-8"))


def _history_there(path: Path, sealer: Any, manifest: dict[str, str]) -> list[str] | None:
    """The history in the folder now, whatever its list says of it. None when it is whole but this computer can't open
    it: that is told when the folder is opened. Raises NewerThere for one that isn't whole yet."""
    raw = path.read_bytes()
    try:
        opened = sealer.open_bytes(raw, LEDGER) if sealer is not None else raw
        lines = _history(opened)
        for line in lines[-1:]:
            json.loads(line)
        return lines
    except (sync_lock.LockError, sync_lock.BackupDamaged, ValueError):
        if manifest.get(LEDGER) == _digest(raw):
            return None
        raise NewerThere("its history isn't whole yet") from None


#: The history, in the folder's own copy of the records.
LEDGER = f"{MACHINE}/export/ledger.jsonl"
#: The history this computer last wrote to a folder, by its path: its hash.
_OWN_HISTORY: dict[str, str] = {}
#: Kept on this computer: the synced folder it is writing, or stopped in the middle of writing.
WRITING = "sync-writing.json"
#: In that note, a file this computer was taking out of the folder.
GONE = ""


def still_writing(ws: Any, folder: Path) -> bool:
    """Whether this computer began writing the synced folder and hasn't finished: what is there without its list may
    be its own."""
    return _mark(ws, folder) is not None


def _mark(ws: Any, folder: Path) -> dict[str, Any] | None:
    try:
        mark = json.loads((ws.private_dir / WRITING).read_text(encoding="utf-8"))
        return mark if mark["folder"] == str(folder) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _remember(ws: Any, folder: Path, *, writing: dict[str, str] | None) -> None:
    """Note what is about to be written to the folder's records ({path: the content's hash, `GONE` for one taken out}),
    beside what an earlier write that was cut off was writing; or, with None, that the write is finished."""
    path = ws.private_dir / WRITING
    if writing is None:
        path.unlink(missing_ok=True)
        return
    before = _mark(ws, folder)
    files = (before or {}).get("files", {} if before is None else None)
    if isinstance(files, dict):
        files = {rel: list(wrote) for rel, wrote in files.items()}
        for rel, digest in writing.items():
            if digest not in files.setdefault(rel, []):
                files[rel].append(digest)
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    write_whole(path, json.dumps({"folder": str(folder), **({"files": files} if files is not None else {})}) + "\n")


ARRIVING = "It may still be arriving from the other computer. Nothing was loaded; try again in a minute."


def copy_listed(path: Path, target: Path, digest: str) -> bool:
    """Copy a file the folder's list names, and say whether the copy itself is what the list says. A load reads only the
    copies: the folder may take in the next version at any moment, and a file checked there can be another when it is
    opened."""
    if not path.is_file():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(path, target)
    except FileNotFoundError:
        return False
    return _hash_file(target) == digest


def _whole_folder(folder: Path, listed: dict[str, str], kept: Path) -> dict[str, dict[str, Path]]:
    """Copies, under `kept`, of the files of the machine copy a load reads, by part and name: those the folder's own
    list names, once every one of them came and is what the list says. The list is written last, so a folder without one
    hasn't come whole. Raises ValueError when something is missing: the folder is still bringing in changes, or was
    damaged."""
    from engine.storage.export import names_records

    parts: dict[str, dict[str, Path]] = {"export": {}, "files": {}, "sources": {}}
    if not listed:
        raise ValueError(f"The synced folder's list of its files ({MANIFEST}) is missing or can't be read. {ARRIVING}")
    for rel, digest in listed.items():
        part = next((p for p in parts if rel.startswith(f"{MACHINE}/{p}/")), None)
        if part is None:
            continue
        path, name = sync_lock.confined(folder, rel), rel.removeprefix(f"{MACHINE}/{part}/")
        target = sync_lock.confined(kept / part, name)
        if not copy_listed(path, target, digest):
            why = "in the synced folder isn't whole" if path.is_file() else "is missing from the synced folder"
            raise ValueError(f"{rel} {why}. {ARRIVING}")
        parts[part][name] = target
    if not names_records(parts["export"]):
        raise ValueError(f"The synced folder's list of its files ({MANIFEST}) names no records. {ARRIVING}")
    return parts


def load_folder(store: Any, folder: Path, cfg: Any = None) -> int:
    """Load a synced folder's machine copy into an empty store. Returns the number of records loaded. A locked folder
    needs `cfg` (the backup key is read from it); a file that is missing, isn't whole or doesn't open stops the load
    before anything is saved, and the same folder loads once it is whole."""
    from engine.legacy_names import private_dir
    from engine.storage.export import import_data, refuse_unless_empty

    export = folder / MACHINE / "export"
    if not export.is_dir():
        raise ValueError(f"{folder} has no workspace in it ({MACHINE}/export is missing)")
    sealer = None
    if sync_lock.locked_folder(folder):
        if cfg is None:
            raise ValueError(sync_lock.NO_KEY)
        sealer = sync_lock.sealer_for(folder, cfg)
    refuse_unless_empty(store)
    listed = read_manifest(folder)
    private = private_dir(store.path.parent)
    private.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thimbleby-folder-", dir=private) as tmp:
        kept = Path(tmp) / "kept"
        whole = _whole_folder(folder, listed, kept)
        parts = {
            part: sync_lock.open_all(sealer, f"{MACHINE}/{part}/", found, Path(tmp) / part)
            for part, found in whole.items()
        }
        data = Path(tmp) / "export" if sealer is not None else kept / "export"
        # A locked file proved itself when it opened; a plain one is what the folder's list says.
        digests = {
            name: _hash_file(path) if sealer is not None else listed[f"{MACHINE}/sources/{name}"]
            for name, path in parts["sources"].items()
        }
        # The files go in once the records are known to be right, and before they are saved, so neither comes alone.
        root = store.path.parent
        count = import_data(store, data, beside=lambda: restore_bytes(root, parts["files"], parts["sources"], digests))
    return count
