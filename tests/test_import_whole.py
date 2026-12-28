"""An import loads whole or not at all (S-2874): every long text the records name, earlier versions too, is looked for
and checked before a record is saved, so what was refused loads into the same place once the files are mended."""

import hashlib
import json
import os
import shutil

import pytest

from engine import files, sync
from engine.cli import main
from engine.intake import hand_in, source_text
from engine.storage import Store, StoreError, export
from engine.storage.export import _names, export_data, import_data
from engine.sync import load_folder
from engine.texts import read_text, text_path
from engine.workspace import Workspace, init_workspace
from tests.test_long_text import TEXT, apply, chapter
from tests.test_long_text import env as env
from tests.test_pipeline import NOW


@pytest.fixture
def two_versions(env, tmp_path):
    """An exported chapter with its text and the one before, and an empty workspace to load it into."""
    ws, cfg, store = env
    record = chapter(env)
    apply(env, [{"op": "p08/rewrite", "chapter": record.id, "text": "Another.\n"}])
    export_data(store, tmp_path / "data")
    digests = {v.data["sha256"]: read_text(store, v.data["sha256"]) for v in store.read().list("text_version")}
    assert TEXT in digests.values() and "Another.\n" in digests.values()
    shutil.copytree(ws.root / "plugins", tmp_path / "other" / "plugins")
    other = Store(tmp_path / "other" / "thimbleby.db", cfg=cfg)
    yield tmp_path / "data", digests, other
    other.close()


def write_list(folder):
    """The list a synced folder keeps of its own files, written last."""
    every = {
        p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file() and p.name != "manifest.json"
    }
    (folder / sync.MANIFEST).write_text(json.dumps({r: sha(p.read_bytes()) for r, p in every.items()}), "utf-8")


def is_empty(store) -> bool:
    texts = text_path(store, "0" * 64).parent
    return not store.read().kinds() and not store.read().sequences() and not (texts.exists() and list(texts.iterdir()))


@pytest.mark.parametrize("damage", ["missing", "changed"])
@pytest.mark.parametrize("which", ["now", "before"])
def test_a_text_missing_or_changed_loads_nothing_and_the_mended_export_loads_there(two_versions, damage, which):
    data, digests, other = two_versions
    digest = next(d for d, text in digests.items() if (text == TEXT) == (which == "before"))
    path = data / "texts" / f"{digest}.txt"
    whole = path.read_bytes()
    path.unlink() if damage == "missing" else path.write_bytes(b"\xff not what it was")
    with pytest.raises(StoreError, match="nothing was loaded") as refused:
        import_data(other, data)
    assert digest in str(refused.value) and damage in str(refused.value)
    assert is_empty(other)
    path.write_bytes(whole)
    assert import_data(other, data) > 0
    assert {d: read_text(other, d) for d in digests} == digests


def test_a_damaged_text_already_in_the_workspace_is_replaced_by_the_right_one(two_versions):
    data, digests, other = two_versions
    kept = text_path(other, next(iter(digests)))
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"half")
    import_data(other, data)
    assert {d: read_text(other, d) for d in digests} == digests


def test_a_refusal_names_a_few_files_and_counts_the_rest():
    assert _names(["b", "a"]) == "texts/a.txt, texts/b.txt"
    assert _names("abcdefg").endswith("texts/e.txt and 2 more")


def test_a_synced_folder_with_a_text_or_a_file_that_is_not_whole_loads_nothing(two_versions, tmp_path):
    data, digests, other = two_versions
    folder = tmp_path / "folder"
    shutil.copytree(data, folder / ".cockpit" / "export")
    path = folder / ".cockpit" / "export" / "texts" / f"{next(iter(digests))}.txt"
    whole = path.read_bytes()
    path.unlink()
    write_list(folder)
    with pytest.raises(StoreError, match="missing"):
        load_folder(other, folder)
    assert is_empty(other)
    path.write_bytes(whole)
    files = folder / ".cockpit" / "files"
    files.mkdir()
    (files / ("a" * 64)).write_bytes(b"something else")
    write_list(folder)
    with pytest.raises(ValueError, match="doesn't match its name"):
        load_folder(other, folder)
    assert is_empty(other)
    shutil.rmtree(files)
    write_list(folder)
    assert load_folder(other, folder) > 0
    with pytest.raises(StoreError, match="needs an empty database"):
        load_folder(other, folder)
    assert json.loads((data / "text_version.json").read_text(encoding="utf-8"))


def sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@pytest.mark.parametrize("then", ["other words", "gone"])
def test_a_text_that_changes_between_the_check_and_the_copy_loads_nothing(two_versions, monkeypatch, then):
    """A folder another program is still writing to: what is kept is what was checked, or nothing (A07)."""
    data, digests, other = two_versions
    path = data / "texts" / f"{max(digests)}.txt"
    whole, real = path.read_bytes(), export._checked_texts

    def then_changed(folder):
        found = real(folder)
        path.write_bytes(b"synced meanwhile") if then == "other words" else path.unlink()
        return found

    with monkeypatch.context() as patch, pytest.raises(StoreError, match="nothing was loaded"):
        patch.setattr(export, "_checked_texts", then_changed)
        import_data(other, data)
    assert not other.read().kinds() and not other.read().sequences()
    path.write_bytes(whole)
    assert import_data(other, data) > 0
    assert {d: read_text(other, d) for d in digests} == digests


@pytest.mark.parametrize("texts_too", [True, False])
def test_a_missing_list_of_versions_loads_nothing(two_versions, texts_too):
    """The chapter still names its text, so what lost its history, and maybe the text with it, is refused (A07)."""
    data, digests, other = two_versions
    held = {p: p.read_bytes() for p in [data / "text_version.json", *(data / "texts").glob("*.txt")]}
    for path in held:
        if texts_too or path.name == "text_version.json":
            path.unlink()
    with pytest.raises(StoreError, match="nothing was loaded"):
        import_data(other, data)
    assert is_empty(other)
    for path, body in held.items():
        path.write_bytes(body)
    assert import_data(other, data) > 0


@pytest.mark.parametrize("refused", [True, False])
def test_a_synced_folder_never_replaces_a_source_that_is_whole(two_versions, tmp_path, refused):
    """Whether the folder is refused or loaded, a whole file stays; a load mends one that is damaged here (A20)."""
    data, _, other = two_versions
    machine, here = tmp_path / "folder" / ".cockpit", other.path.parent / "sources"
    shutil.copytree(data, machine / "export")
    if refused:
        (machine / "export" / "not-a-kind.json").write_text("[]", encoding="utf-8")
    whole, mended = b"As it was handed in.\n", b"Another one.\n"
    (machine / "sources").mkdir()
    here.mkdir()
    for body, kept, offered in ((whole, whole, b"damaged"), (mended, b"half", mended)):
        (here / f"{sha(body)}.txt").write_bytes(kept)
        (machine / "sources" / f"{sha(body)}.txt").write_bytes(offered)
    write_list(tmp_path / "folder")
    if refused:
        with pytest.raises(StoreError, match="enable the record plugins"):
            load_folder(other, tmp_path / "folder")
    else:
        assert load_folder(other, tmp_path / "folder") > 0
    assert (here / f"{sha(whole)}.txt").read_bytes() == whole
    assert (here / f"{sha(mended)}.txt").read_bytes() == (b"half" if refused else mended)
    assert sorted(p.name for p in here.iterdir()) == sorted(f"{sha(b)}.txt" for b in (whole, mended))


@pytest.mark.parametrize("when", ["as the folder is read", "as they are put in place"])
def test_a_full_disk_while_the_files_go_in_loads_nothing_and_leaves_no_part_of_one(
    two_versions, tmp_path, monkeypatch, when
):
    """The copy of a file stops half way: no record, no piece of a file, and the same folder loads later (A20)."""
    data, _, other = two_versions
    copy = shutil.copyfile
    machine, body = tmp_path / "folder" / ".cockpit", b"As it was handed in.\n"
    shutil.copytree(data, machine / "export")
    (machine / "sources").mkdir()
    (machine / "sources" / f"{sha(body)}.txt").write_bytes(body)
    write_list(tmp_path / "folder")

    def full(source, target):
        if (when == "as they are put in place") != target.name.endswith(".loading"):
            return copy(source, target)
        target.write_bytes(b"As it")
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch, pytest.raises(OSError, match="No space left"):
        patch.setattr("engine.sync.shutil.copyfile", full)
        load_folder(other, tmp_path / "folder")
    assert is_empty(other) and not list((other.path.parent / "sources").glob("*"))
    assert load_folder(other, tmp_path / "folder") > 0
    assert [p.read_bytes() for p in (other.path.parent / "sources").iterdir()] == [body]


def test_an_earlier_version_missing_from_its_own_list_loads_nothing(two_versions):
    """The history names it, so the export isn't whole though no record misses it (A07)."""
    data, digests, other = two_versions
    listed, digest = data / "text_version.json", next(d for d, text in digests.items() if text == TEXT)
    whole = listed.read_text(encoding="utf-8")
    listed.write_text(json.dumps([r for r in json.loads(whole) if r["sha256"] != digest]), encoding="utf-8")
    (data / "texts" / f"{digest}.txt").unlink()
    with pytest.raises(StoreError, match="is in the history"):
        import_data(other, data)
    assert is_empty(other)
    listed.write_text(whole, encoding="utf-8")
    (data / "texts" / f"{digest}.txt").write_bytes(TEXT.encode())  # as exported: no Windows line ends
    assert import_data(other, data) > 0


@pytest.fixture
def with_files(env, two_versions, tmp_path):
    """A synced folder's machine copy with an attachment and a source, and an empty workspace to load it into."""
    ws, cfg, store = env
    _, _, other = two_versions
    body, words = b"Made-up attachment.\n", "Made-up words that were pasted."
    record = files.add_file(store, cfg, body, name="demo.txt", media_type="text/plain")
    source = hand_in(ws, store, pasted=words, now=NOW).source
    folder = tmp_path / "folder"
    for rel, item in sync.machine_files(store, ws).items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(item if isinstance(item, bytes) else item.path.read_bytes())
    write_list(folder)
    name = f"{store.read().get('source', source).data['content_hash']}.txt"
    parts = {
        "the record of the source": folder / sync.MACHINE / "export" / "source.json",
        "attachment": folder / sync.MACHINE / "files" / record.data["sha256"],
        "source": folder / sync.MACHINE / "sources" / name,
    }

    def loaded():
        there = Workspace(other.path.parent)
        return files.read_bytes(other, record.id)[1] == body and source_text(there, other, source) == words

    return folder, parts, other, loaded


@pytest.mark.parametrize("fault", ["missing", "cut short"])
@pytest.mark.parametrize("which", ["attachment", "source", "the record of the source"])
def test_a_folder_still_arriving_loads_nothing_and_loads_once_it_is_whole(with_files, fault, which):
    """A file the folder's own list names that didn't come, or came in part, refuses the load (A25, A26)."""
    folder, parts, other, loaded = with_files
    whole = parts[which].read_bytes()
    parts[which].unlink() if fault == "missing" else parts[which].write_bytes(whole[:9])
    with pytest.raises(ValueError, match="Nothing was loaded"):
        load_folder(other, folder)
    assert is_empty(other) and not list(other.path.parent.rglob("*.loading"))
    parts[which].write_bytes(whole)
    assert load_folder(other, folder) > 0 and loaded()


@pytest.mark.parametrize("list_is", ["not there", "cut short", "no list"])
@pytest.mark.parametrize("others", ["all there", "a source and its record not there"])
def test_a_folder_without_its_own_list_has_not_come_whole(with_files, list_is, others):
    """The list is written last, so without it nobody can tell what is still to come (A25)."""
    folder, parts, other, loaded = with_files
    late = [folder / sync.MANIFEST]
    late += [parts["source"], parts["the record of the source"]] if others != "all there" else []
    whole = {path: path.read_bytes() for path in late}
    for path in late:
        path.unlink()
    if list_is != "not there":
        late[0].write_bytes(whole[late[0]][:40] if list_is == "cut short" else b"[]")
    with pytest.raises(ValueError, match="try again in a minute"):
        load_folder(other, folder)
    assert is_empty(other)
    for path, body in whole.items():
        path.write_bytes(body)
    assert load_folder(other, folder) > 0 and loaded()


@pytest.mark.parametrize("late", ["the list", "the records", "a listed file"])
def test_the_import_command_says_in_one_line_that_a_folder_is_still_arriving(with_files, capsys, late):
    folder, parts, _, _ = with_files
    ws = init_workspace(folder.parent / "receiving", git=False)
    ws.db_path.rename(folder.parent / "first.db")  # a new workspace has its own first records; a load needs none
    Store(ws.db_path, cfg=ws.config()).close()
    away = {"the list": folder / sync.MANIFEST, "the records": folder / sync.MACHINE / "export"}
    away.get(late, parts["source"]).rename(folder.parent / "away")
    assert main(["import", "-w", str(ws.root), str(folder)]) == 1
    said = capsys.readouterr()
    assert said.err.startswith("thimbleby: ") and said.err.count("\n") == 1 and "Loaded" not in said.out
    store = Store(ws.db_path, cfg=ws.config())
    kinds = store.read().kinds()
    store.close()
    assert not kinds


@pytest.mark.parametrize("which", ["attachment", "source"])
def test_a_file_that_goes_away_after_the_check_is_loaded_as_it_was_checked(with_files, monkeypatch, which):
    """What the folder does next is the next load's: this one reads its own checked copies only (S-2928)."""
    folder, parts, other, loaded = with_files
    opened, away = sync.sync_lock.open_all, folder.parent / "away"

    def gone(sealer, prefix, found, target):
        if prefix.endswith("export/"):
            parts[which].rename(away)
        return opened(sealer, prefix, found, target)

    monkeypatch.setattr("engine.sync.sync_lock.open_all", gone)
    assert load_folder(other, folder) > 0 and loaded()
    assert away.exists()


def test_a_list_that_names_no_records_or_leaves_a_file_out_never_loads_it(with_files):
    """Only what the list names is loaded, and a list with files but no records isn't a workspace (S-2928)."""
    folder, parts, other, loaded = with_files
    listed = folder / sync.MANIFEST
    whole = listed.read_text(encoding="utf-8")
    no_records = {rel: digest for rel, digest in json.loads(whole).items() if "/export/" not in rel}
    listed.write_text(json.dumps(no_records), encoding="utf-8")
    with pytest.raises(ValueError, match="names no records"):
        load_folder(other, folder)
    assert is_empty(other)
    # The history and the counters alone would load as an empty workspace, and one kind left out as a part of one.
    last = ("ledger.jsonl", "_sequences.json")
    for kept, why in (
        (lambda rel: rel.endswith(last), "names no records"),
        (lambda rel: not rel.endswith("/person.json"), "missing from the file"),
    ):
        some = {rel: digest for rel, digest in json.loads(whole).items() if "/export/" not in rel or kept(rel)}
        listed.write_text(json.dumps(some), encoding="utf-8")
        with pytest.raises((ValueError, StoreError), match=why):
            load_folder(other, folder)
        assert is_empty(other)
    listed.write_text(whole, encoding="utf-8")
    export = folder / sync.MACHINE / "export"
    stray = next(p for kind in sorted(other.plugins.records) if not (p := export / f"{kind}.json").exists())
    stray.write_text("[not a list yet", encoding="utf-8")
    assert load_folder(other, folder) > 0 and loaded()


@pytest.mark.parametrize("which", ["attachment", "source"])
def test_a_file_that_changes_while_it_is_copied_is_not_kept(with_files, monkeypatch, which):
    folder, parts, other, loaded = with_files
    whole, copy = parts[which].read_bytes(), shutil.copyfile

    def changed(source, target):
        if source == parts[which]:
            source.write_bytes(b"Changed since")
        return copy(source, target)

    with monkeypatch.context() as patch, pytest.raises(ValueError, match="Nothing was loaded"):
        patch.setattr("engine.sync.shutil.copyfile", changed)
        load_folder(other, folder)
    assert is_empty(other)
    parts[which].write_bytes(whole)
    assert load_folder(other, folder) > 0 and loaded()


def test_a_file_here_is_read_again_before_it_is_taken_for_whole(tmp_path):
    """One of the same size and time as before isn't the same file by that (A24)."""
    words, name = b"Made-up words", f"{sha(b'Made-up words')}.txt"
    here, there = tmp_path / "ws" / "sources" / name, tmp_path / name
    here.parent.mkdir(parents=True)
    for path in (here, there):
        path.write_bytes(words)
    os.utime(here, (1234567890, 1234567890))
    sync.file_digest(here)
    here.write_bytes(b"Other words!!")
    os.utime(here, (1234567890, 1234567890))
    sync.restore_bytes(tmp_path / "ws", {}, {name: there})
    assert here.read_bytes() == words
