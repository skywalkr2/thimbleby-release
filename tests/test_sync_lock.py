"""The synced folder's mail and history are locked with the backup key (S-1420), and a folder can only name files that
belong inside the places it is loaded into (S-1507)."""

import hashlib
import json

import pytest

from engine import sync_lock
from engine.config import load_config
from engine.storage import Store
from tests.conftest import lock_with_a_key
from tests.test_handover import change, projects, set_folder, two  # noqa: F401  (two is a fixture)
from tests.test_handover import write as write_computer
from tests.test_pipeline import NOW
from tests.test_sync import apply, env, series_and_book, workspace, write  # noqa: F401  (env is a fixture)

MAIL = "The harbor master moved the Quillfeather rota to Thursday evening."
NOTE = "Remember the Tidewrack ledger is kept in the blue binder."


def seed(env):  # noqa: F811
    """A pasted mail (a source), a note (a record's text) and a section of a book (project text)."""
    from engine.intake import hand_in

    ws, cfg, store, _ = env
    series_and_book(env)
    hand_in(ws, store, note=NOTE, pasted=f"Ferry rota\n\n{MAIL}\n", cfg=cfg)


def every_file(folder):
    return {p.relative_to(folder).as_posix(): p for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_scan_of_every_byte_finds_no_mail_sentence_and_no_record_text(env):  # noqa: F811
    _, _, _, folder = env
    seed(env)
    write(env)
    files = every_file(folder)
    assert any(rel.startswith(".cockpit/export/") for rel in files)
    for rel, path in files.items():
        data = path.read_bytes()
        assert MAIL.encode() not in data, rel
        if rel.startswith(".cockpit/") and rel not in sync_lock.CONTROL:
            assert NOTE.encode() not in data, rel
            assert b"Nobody on the pier waved" not in data, rel
            assert b"Lake Ferries" not in data, rel
    # The project's own files stay readable in other programs.
    assert any(b"Nobody on the pier waved" in p.read_bytes() for rel, p in files.items() if not rel.startswith("."))


def test_the_control_files_stay_readable_and_hold_no_secret(env):  # noqa: F811
    ws, cfg, _, folder = env
    seed(env)
    write(env)
    for name in (".cockpit/manifest.json", ".cockpit/index.json", sync_lock.ENCRYPTION):
        assert (folder / name).is_file(), name
        json.loads((folder / name).read_text(encoding="utf-8"))
    secret = sync_lock.secret_for(cfg).encode()
    assert all(secret not in p.read_bytes() for p in every_file(folder).values())
    assert all(secret not in p.read_bytes() for p in every_file(ws.private_dir).values())


def test_a_handover_round_trip_works_with_the_key(two):  # noqa: F811
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    release(a, cfg_a)
    assert b"Harbor Survey" not in (folder / ".cockpit" / "export" / "project.json").read_bytes()
    assert open_workspace(b, cfg_b).action == "loaded"
    assert "Harbor Survey" in projects(b, cfg_b)


def test_a_folder_locked_with_another_key_is_refused_and_nothing_is_written(env, tmp_path):  # noqa: F811
    from engine.handover import Refused, load_from_folder
    from engine.sync import folder_problem, write_folder

    ws, cfg, store, folder = env
    seed(env)
    write(env)
    before = {rel: p.read_bytes() for rel, p in every_file(folder).items()}
    apply(env, [{"op": "project.add", "name": "Another"}])
    wrong = ws.config_dir / "storage.yaml"
    import yaml

    storage = yaml.safe_load(wrong.read_text(encoding="utf-8"))
    wrong.write_text(
        yaml.safe_dump(lock_with_a_key(ws, storage, key="another made-up key", name="other-key")), encoding="utf-8"
    )
    other = load_config(ws.config_dir, env={})
    assert "another backup key" in folder_problem(ws, other)
    with pytest.raises(ValueError, match="another backup key"):
        write_folder(store, ws, other)
    with pytest.raises(Refused, match="another backup key"):
        load_from_folder(ws, other)
    assert {rel: p.read_bytes() for rel, p in every_file(folder).items()} == before


def test_no_key_is_refused_with_a_plain_reason_and_nothing_is_written(tmp_path):
    from engine.sync import folder_problem, write_folder

    folder = tmp_path / "synced"
    folder.mkdir()
    ws, cfg, store = workspace(tmp_path, folder=folder)
    try:
        import yaml

        storage = yaml.safe_load((ws.config_dir / "storage.yaml").read_text(encoding="utf-8"))
        storage["backups"].pop("encrypt")
        (ws.config_dir / "storage.yaml").write_text(yaml.safe_dump(storage), encoding="utf-8")
        bare = load_config(ws.config_dir, env={})
        assert "backup key" in folder_problem(ws, bare)
        with pytest.raises(ValueError, match="backup key"):
            write_folder(store, ws, bare)
        assert list(folder.iterdir()) == []
    finally:
        store.close()


def test_a_pass_with_nothing_new_rewrites_no_locked_file(env):  # noqa: F811
    seed(env)
    write(env)
    _, _, _, folder = env
    sealed = {rel: p.read_bytes() for rel, p in every_file(folder).items() if rel.startswith(".cockpit/")}
    again = write(env)
    assert again.written == []
    assert {rel: p.read_bytes() for rel, p in every_file(folder).items() if rel.startswith(".cockpit/")} == sealed
    apply(env, [{"op": "project.add", "name": "Another"}])
    changed = write(env)
    assert changed.written
    assert not any("/sources/" in rel or rel.startswith(".cockpit/sources/") for rel in changed.written)


def test_an_old_plain_folder_is_converted_on_the_first_write_with_a_key(env, monkeypatch):  # noqa: F811
    ws, cfg, store, folder = env
    seed(env)
    with monkeypatch.context() as old:
        old.setattr(sync_lock, "sealer_for", lambda *a, **k: None)  # how a folder was written before it was locked
        write(env)
    assert not (folder / ".cockpit" / "encryption.json").exists()
    assert any(MAIL.encode() in p.read_bytes() for p in every_file(folder).values())
    write(env)
    assert (folder / ".cockpit" / "encryption.json").is_file()
    assert all(MAIL.encode() not in p.read_bytes() for p in every_file(folder).values())
    assert all(
        NOTE.encode() not in p.read_bytes() for rel, p in every_file(folder).items() if rel.startswith(".cockpit/")
    )
    manifest = json.loads((folder / ".cockpit" / "manifest.json").read_text(encoding="utf-8"))
    export = ".cockpit/export/project.json"
    assert manifest[export] == hashlib.sha256((folder / export).read_bytes()).hexdigest()


def test_a_sealed_file_moved_to_another_name_does_not_open(env):  # noqa: F811
    from engine.backup_crypto import BackupDamaged

    _, cfg, _, folder = env
    seed(env)
    write(env)
    sealer = sync_lock.sealer_for(folder, cfg)
    one, two_ = (folder / ".cockpit" / "export" / n for n in ("project.json", "ledger.jsonl"))
    with pytest.raises(BackupDamaged):
        sealer.open_bytes(one.read_bytes(), ".cockpit/export/ledger.jsonl")
    assert sealer.open_bytes(two_.read_bytes(), ".cockpit/export/ledger.jsonl")


def test_a_file_that_does_not_open_stops_the_take_over_with_nothing_loaded(two):  # noqa: F811
    from engine.handover import Refused, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    release(a, cfg_a)
    # A different sealed file put in its place, with the manifest made to match, as a damaged copy would be.
    swap = folder / ".cockpit" / "export" / "project.json"
    swap.write_bytes((folder / ".cockpit" / "export" / "ledger.jsonl").read_bytes())
    manifest = json.loads((folder / ".cockpit" / "manifest.json").read_text(encoding="utf-8"))
    manifest[".cockpit/export/project.json"] = hashlib.sha256(swap.read_bytes()).hexdigest()
    (folder / ".cockpit" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    before = b.db_path.read_bytes() if b.db_path.exists() else None
    with pytest.raises(Refused, match="nothing was loaded|Nothing was loaded"):
        open_workspace(b, cfg_b)
    assert (b.db_path.read_bytes() if b.db_path.exists() else None) == before


# ---- S-1507: names from the folder ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["../x.txt", "/etc/x.txt", "a//b", "a/./b", "C:/x", "a\\b", "", ".."])
def test_a_name_that_leaves_its_place_is_refused(name, tmp_path):
    with pytest.raises(sync_lock.UnsafeName):
        sync_lock.confined(tmp_path, name)


def test_a_name_through_a_link_that_leaves_its_place_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    base = tmp_path / "base"
    base.mkdir()
    (base / "link").symlink_to(outside)
    with pytest.raises(sync_lock.UnsafeName):
        sync_lock.confined(base, "link/x.txt")


def test_restoring_refuses_names_that_are_not_what_the_app_keeps_before_writing(tmp_path):
    from engine.sync import restore_bytes

    root = tmp_path / "ws"
    root.mkdir()
    made = tmp_path / "made.txt"
    made.write_text("text", encoding="utf-8")
    digest = hashlib.sha256(made.read_bytes()).hexdigest()
    for sources in ({"../escape.txt": made}, {"/tmp/escape.txt": made}, {"notes.txt": made}, {f"{digest}.md": made}):
        with pytest.raises(ValueError, match="source text"):
            restore_bytes(root, {}, sources)
    with pytest.raises(ValueError, match="isn't a file this app keeps"):
        restore_bytes(root, {"../escape": made}, {})
    assert list(root.iterdir()) == [] and not (tmp_path / "escape.txt").exists()
    restore_bytes(root, {digest: made}, {f"{digest}.txt": made})
    assert (root / "sources" / f"{digest}.txt").read_text(encoding="utf-8") == "text"


@pytest.mark.parametrize(
    "rel",
    [
        ".cockpit/config/../../escape.txt",
        ".cockpit/plugin-data/../../escape.txt",
        ".cockpit/export/../../escape.txt",
        ".cockpit/sources/notes.txt",
        ".cockpit/sources/../../escape.txt",
        ".cockpit/files/not-a-hash",
    ],
)
def test_a_manifest_naming_a_place_outside_is_refused_before_anything_is_written(two, rel):  # noqa: F811
    from engine.handover import Refused, load_from_folder, open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    release(a, cfg_a)
    planted = (folder / rel).resolve()
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.write_bytes(b"planted")
    manifest_path = folder / ".cockpit" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[rel] = hashlib.sha256(b"planted").hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = sorted(p.relative_to(b.root).as_posix() for p in b.root.rglob("*"))
    with pytest.raises(Refused, match="Nothing was loaded"):
        load_from_folder(b, cfg_b)
    assert sorted(p.relative_to(b.root).as_posix() for p in b.root.rglob("*")) == before
    with pytest.raises(Refused, match="Nothing was loaded"):
        open_workspace(b, cfg_b)


# ---- mail sentences stay out of the readable record files (S-1704) ----------------------------------------------

ASKED = "Please send me the signed Tidewrack contract by Friday."
LATER = "Just checking on the Tidewrack contract again."


def mail_backed_records(ws, cfg):
    """A pasted mail, and a to-do and a fact resting on it, as a run on it records them: the evidence quotes the mail,
    the to-do's due date was read from its words and a later reply is news with its own quote."""
    from engine.intake import hand_in
    from engine.storage import Store, WriteContext

    store = Store(ws.db_path, cfg=cfg)
    try:
        hand_in(ws, store, pasted=f"Contract\n\n{ASKED}\n\n{LATER}\n", cfg=cfg)
        view = store.read()
        source = view.list("source")[-1].id
        me = view.list("person")[0].id
        evidence = {"source": source, "quote": ASKED}
        with store.transaction() as tx:
            context = WriteContext(actor="pm", trust="trusted", op="test.sync_lock")
            action = tx.create(
                "action",
                {
                    "text": "Send the signed contract",
                    "owners": [{"person": me}],
                    "source": source,
                    "evidence": evidence,
                    "due_words": "by Friday",
                    "news": [{"on": "2026-12-20", "text": "Asked again", "quote": LATER, "source": source}],
                },
                context,
            ).id
            fact = tx.create(
                "fact", {"text": "The contract is due Friday", "source": source, "evidence": evidence}, context
            ).id
        view = store.read()
        return {kind: view.get(kind, rid).data for kind, rid in (("action", action), ("fact", fact))}, action, fact
    finally:
        store.close()


def readable(folder):
    return {rel: p for rel, p in every_file(folder).items() if not sync_lock.is_locked(rel, None)}


def test_a_to_do_and_a_fact_quoting_a_mail_leave_no_mail_sentence_in_any_readable_file(two):  # noqa: F811
    from engine.handover import open_workspace, release
    from engine.storage import Store

    a, cfg_a, b, cfg_b, folder = two
    before, action, fact = mail_backed_records(a, cfg_a)
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    release(a, cfg_a)
    files = every_file(folder)
    for rel, path in files.items():
        data = path.read_bytes()
        assert ASKED.encode() not in data and LATER.encode() not in data and b"by Friday" not in data, rel
    # The record files are still there and readable, without the words.
    [action_file] = [
        p.read_text(encoding="utf-8") for rel, p in readable(folder).items() if rel.endswith(f"actions/{action}.md")
    ]
    [fact_file] = [
        p.read_text(encoding="utf-8") for rel, p in readable(folder).items() if rel.endswith(f"facts/{fact}.yaml")
    ]
    assert "Send the signed contract" in action_file and "Asked again" in action_file
    assert "The contract is due Friday" in fact_file
    # The machine copy keeps the words sealed, and a round trip restores every record exactly.
    assert open_workspace(b, cfg_b).action == "loaded"
    store = Store(b.db_path, cfg=cfg_b)
    try:
        view = store.read()
        assert view.get("action", action).data == before["action"]
        assert view.get("fact", fact).data == before["fact"]
    finally:
        store.close()


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_an_edit_in_another_program_changes_only_what_was_edited_and_never_the_locked_words(two, ending):  # noqa: F811
    """Whichever way that program ends its lines."""
    from engine import outside
    from engine.handover import open_workspace
    from engine.storage import Store

    a, cfg_a, _, _, folder = two
    _, action, _ = mail_backed_records(a, cfg_a)
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    [(rel, path)] = [(rel, p) for rel, p in readable(folder).items() if rel.endswith(f"actions/{action}.md")]
    edited = path.read_text(encoding="utf-8").replace("Send the signed contract", "Send the countersigned contract")
    path.write_bytes(edited.replace("\n", ending).encode("utf-8"))
    store = Store(a.db_path, cfg=cfg_a)
    try:
        assert outside.pick_up(store, a, cfg_a) == [rel]
        outcome = outside.pending(cfg_a)[rel]
        assert "problem" not in outcome
        [op] = [o["op"] for o in store.read().get("changeset", outcome["changeset"]).data["ops"]]
    finally:
        store.close()
    # Held for the person's review, as every outside field edit is, and it holds the edit alone.
    assert op["op"] == "record.edit" and op["fields"] == {"text": "Send the countersigned contract"}


def test_an_edit_to_a_field_holding_locked_words_is_refused_in_plain_words(two):  # noqa: F811
    from engine import outside
    from engine.handover import open_workspace
    from engine.storage import Store

    a, cfg_a, _, _, folder = two
    _, action, _ = mail_backed_records(a, cfg_a)
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    [(rel, path)] = [(rel, p) for rel, p in readable(folder).items() if rel.endswith(f"actions/{action}.md")]
    path.write_text(path.read_text(encoding="utf-8").replace("Asked again", "Asked a third time"), encoding="utf-8")
    store = Store(a.db_path, cfg=cfg_a)
    try:
        outside.pick_up(store, a, cfg_a)
    finally:
        store.close()
    assert "news" in outside.pending(cfg_a)[rel]["problem"] and "locked" in outside.pending(cfg_a)[rel]["problem"]


@pytest.mark.parametrize("way", ["the other computer's own loading", "the import command"])
def test_a_sync_that_arrives_while_the_folder_is_read_never_mixes_two_versions(two, monkeypatch, way):  # noqa: F811
    """What is loaded is what was checked, all of it from one version of the folder; the next one comes after it."""
    from engine import sync
    from engine.handover import load_from_folder, open_workspace, release
    from engine.intake import hand_in, source_text

    a, cfg_a, b, cfg_b, folder = two
    open_workspace(a, cfg_a)
    store = Store(a.db_path, cfg=cfg_a)
    first = hand_in(a, store, pasted="First made-up words", now=NOW).source
    sync.write_folder(store, a, cfg_a)
    second = hand_in(a, store, pasted="Second made-up words", now=NOW).source
    real, arrived = sync.sync_lock.open_all, []

    def arrives(sealer, prefix, found, target):
        if not arrived:
            arrived.append(sync.write_folder(store, a, cfg_a))
        return real(sealer, prefix, found, target)

    def load():
        if way == "the import command":
            b.db_path.unlink(missing_ok=True)
            there = Store(b.db_path, cfg=cfg_a)  # with the add-ons the folder's records need
            sync.load_folder(there, folder, cfg_b)
            there.close()
        else:
            load_from_folder(b, cfg_b)
        there = Store(b.db_path, cfg=cfg_b)
        try:
            return {
                s: source_text(b, there, s) if there.read().get("source", s) is not None else None
                for s in (first, second)
            }
        finally:
            there.close()

    try:
        with monkeypatch.context() as patch:
            patch.setattr("engine.sync.sync_lock.open_all", arrives)
            assert load() == {first: "First made-up words", second: None}
        assert arrived and load() == {first: "First made-up words", second: "Second made-up words"}
    finally:
        store.close()
        release(a, cfg_a)


@pytest.mark.parametrize("list_is", ["not there", "without records"])
def test_a_folder_whose_list_names_no_records_never_replaces_what_is_here(two, list_is):  # noqa: F811
    from engine.handover import Refused, load_from_folder, open_workspace

    a, cfg_a, _, _, folder = two
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    listed = folder / ".cockpit" / "manifest.json"
    names = json.loads(listed.read_text(encoding="utf-8"))
    listed.unlink()
    if list_is == "without records":
        listed.write_text(json.dumps({r: d for r, d in names.items() if "/export/" not in r}), encoding="utf-8")
    with pytest.raises(Refused, match="still bringing in changes"):
        load_from_folder(a, cfg_a)
    assert "Harbor Survey" in projects(a, cfg_a)


def test_an_add_ons_data_files_arrive_from_a_locked_folder(two):  # noqa: F811
    from engine.handover import open_workspace, release

    a, cfg_a, b, cfg_b, folder = two
    path = a.root / "plugin-data" / "made-up" / "words.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("one: two\n", encoding="utf-8")
    change(a, cfg_a, "Harbor Survey")
    open_workspace(a, cfg_a)
    write_computer(a, cfg_a)
    release(a, cfg_a)
    assert b"one: two" not in (folder / ".cockpit" / "plugin-data" / "made-up" / "words.yaml").read_bytes()
    assert open_workspace(b, cfg_b).action == "loaded"
    assert (b.root / "plugin-data" / "made-up" / "words.yaml").read_text(encoding="utf-8") == "one: two\n"
