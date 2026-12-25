"""Finishing a forget that a crash or a locked file cut short (S-1573, design 5.2): what is left is written down before
the change is saved, the next start or the next forget request carries on past a file another program holds, and
Today says so while anything is left. What is left is kept for each forgotten person on their own (S-2414)."""

import hashlib
import json
import pathlib
from datetime import UTC, datetime

import pytest

from engine import forget_cleanup, today_queue
from engine.people_forget import forget_person
from engine.storage import Store, WriteContext
from tests.test_person_forget_reach import MAIL, _seed


@pytest.fixture
def env(workspace):
    cfg = workspace.config(env={})
    store = Store(workspace.db_path, cfg=cfg)
    yield workspace, cfg, store
    store.close()


def _mail_file(ws):
    return ws.sources_dir / f"{hashlib.sha256(MAIL.encode()).hexdigest()}.txt"


def _locked(monkeypatch, locked: pathlib.Path):
    """Deleting `locked` fails as it does while another program holds it open; every other file deletes as usual."""
    unlink = pathlib.Path.unlink

    def held(self, missing_ok=False):
        if self == locked:
            raise PermissionError(13, "The file is in use by another program", str(self))
        return unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(pathlib.Path, "unlink", held)


def _forget(ws, cfg, store, ids):
    version = store.read().get("person", ids["person"]).version
    return forget_person(ws, store, cfg, ids["person"], read_version=version, summary="Forgot a person")


def _lines(ws, store, cfg):
    return [line for line in today_queue.queue(ws, store, cfg, datetime.now(UTC)) if line.kind == "forget_unfinished"]


def test_a_locked_file_is_skipped_the_rest_go_and_the_next_start_finishes_it(env, monkeypatch):
    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    mail, kept = _mail_file(ws), ids["bytes"]
    assert mail.is_file() and kept.is_file()

    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, ids)

    assert mail.is_file(), "the locked file is still there"
    assert not kept.exists(), "the files after it were deleted all the same"
    assert not (ws.root / "evals" / "private-tide-chart.yaml").exists(), "the evaluation cases were reached too"
    [left] = forget_cleanup.unfinished(ws)
    assert left.left == (mail.relative_to(ws.root).as_posix(),)
    [line] = _lines(ws, store, cfg)
    assert line.count == 1

    # The next start (the program let go of the file) finishes it, and the line goes.
    assert forget_cleanup.finish(ws, store) == []
    assert not mail.exists()
    assert forget_cleanup.read(ws) == []
    assert _lines(ws, store, cfg) == []


def test_a_crash_after_the_change_is_saved_is_finished_at_the_next_start(env, monkeypatch):
    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    mail, kept = _mail_file(ws), ids["bytes"]

    with monkeypatch.context() as patched:
        # The app stops between saving the change and deleting its files.
        patched.setattr(forget_cleanup, "finish", lambda *_: [])
        _forget(ws, cfg, store, ids)

    assert mail.is_file() and kept.is_file(), "nothing was deleted before the stop"
    assert forget_cleanup.read(ws), "what was left to do was written down before the change was saved"
    assert _lines(ws, store, cfg) == [], "nothing was tried yet, so Today has nothing to say"

    assert forget_cleanup.finish(ws, store) == []
    assert not mail.exists() and not kept.exists()
    assert not (ws.root / "evals" / "private-tide-chart.yaml").exists()
    assert forget_cleanup.read(ws) == []


def test_the_app_start_finishes_what_was_left(env, monkeypatch):
    from api.app import create_app

    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    mail = _mail_file(ws)
    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, ids)
    assert forget_cleanup.unfinished(ws)
    store.close()

    create_app(ws, cfg, "test-token", start_worker=False)

    assert not mail.exists()
    assert forget_cleanup.read(ws) == []


def test_asking_to_forget_them_again_finishes_what_was_left(env, monkeypatch):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    mail = _mail_file(ws)
    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, ids)
        store.close()
        # The program still holds the file when the app starts, so the start can't finish it either.
        client = TestClient(create_app(ws, cfg, "test-token", start_worker=False))
    assert mail.is_file() and forget_cleanup.unfinished(ws)
    client.headers["Authorization"] = "Bearer test-token"
    api = cfg.server.base_path.rstrip("/") + "/api"

    done = client.post(f"{api}/records/person/{ids['person']}/forget", json={"read_version": 1})

    assert done.status_code == 200 and done.json()["refused"] == "forgotten"
    assert not mail.exists()
    assert forget_cleanup.read(ws) == []


def test_a_forget_the_applier_refuses_leaves_nothing_written_down(env):
    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    with pytest.raises(Exception):  # noqa: B017 - any refusal: the point is what is left behind
        forget_person(ws, store, cfg, ids["person"], read_version=0, summary="Forgot a person")
    assert forget_cleanup.read(ws) == []
    assert _mail_file(ws).is_file()


OTHER_MAIL = "From: Odalys Fenwright <odalys@example.com>\nThe gate opens at six."


def _other(ws, store):
    """A second person with a mail of their own, so each forgetting has a file to delete."""
    digest = hashlib.sha256(OTHER_MAIL.encode()).hexdigest()
    (ws.sources_dir / f"{digest}.txt").write_text(OTHER_MAIL, encoding="utf-8")
    ctx = WriteContext(actor="engine", trust="trusted", op="seed")
    with store.transaction() as tx:
        person = tx.create(
            "person",
            {
                "full_name": "Odalys Fenwright",
                "first_name": "Odalys",
                "how_to_reach": {"email": ["odalys@example.com"]},
            },
            ctx,
        )
        tx.create(
            "snapshot",
            {
                "source": "inbox",
                "key": "m2",
                "title": "Gate",
                "content_hash": digest,
                "author": "Odalys Fenwright <odalys@example.com>",
                "seen_at": datetime.now(UTC).isoformat(),
                "message": {
                    "sender": "Odalys Fenwright <odalys@example.com>",
                    "received": datetime.now(UTC).isoformat(),
                    "participants": ["odalys@example.com"],
                },
            },
            ctx,
        )
    return {"person": person.id}, ws.sources_dir / f"{digest}.txt"


def test_a_second_forgetting_leaves_the_first_ones_unfinished_copies_written_down(env, monkeypatch):
    ws, cfg, store = env
    first = _seed(ws, cfg, store)
    second, other_mail = _other(ws, store)
    mail = _mail_file(ws)

    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, first)
        _forget(ws, cfg, store, second)

        assert not other_mail.exists(), "the second one's copies went"
        [left] = forget_cleanup.unfinished(ws)
        assert left.person == first["person"]
        assert left.left == (mail.relative_to(ws.root).as_posix(),)
        [line] = _lines(ws, store, cfg)
        assert line.count == 1

    # A restart between them changes nothing: what is left is read from the file, and finished.
    assert forget_cleanup.finish(ws, Store(ws.db_path, cfg=cfg)) == []
    assert not mail.exists()
    assert _lines(ws, store, cfg) == []


def test_two_forgettings_with_a_locked_file_each_keep_a_line_until_their_own_is_done(env, monkeypatch):
    ws, cfg, store = env
    first = _seed(ws, cfg, store)
    second, other_mail = _other(ws, store)
    mail = _mail_file(ws)

    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, first)
    with monkeypatch.context() as patched:
        # The app stops between saving the second change and deleting its files.
        patched.setattr(forget_cleanup, "finish", lambda *_: [])
        _forget(ws, cfg, store, second)
    with monkeypatch.context() as patched:
        unlink = pathlib.Path.unlink
        held = {mail, other_mail}

        def refuse(self, missing_ok=False):
            if self in held:
                raise PermissionError(13, "The file is in use by another program", str(self))
            return unlink(self, missing_ok=missing_ok)

        patched.setattr(pathlib.Path, "unlink", refuse)
        forget_cleanup.finish(ws, store)
        lines = _lines(ws, store, cfg)
        assert len(lines) == 2 and len({line.key for line in lines}) == 2
        assert all(line.waiting_since for line in lines), "the lines are told apart by when each was forgotten"

        held.discard(mail)
        forget_cleanup.finish(ws, store)
        [line] = _lines(ws, store, cfg)
        assert second["person"] in line.key
        assert not mail.exists() and other_mail.is_file()

    assert forget_cleanup.finish(ws, store) == []
    assert not other_mail.exists() and _lines(ws, store, cfg) == []


def test_a_second_forgetting_that_fails_clears_nothing_of_the_first(env, monkeypatch):
    ws, cfg, store = env
    first = _seed(ws, cfg, store)
    second, other_mail = _other(ws, store)
    mail = _mail_file(ws)
    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, first)
        with pytest.raises(Exception):  # noqa: B017 - any refusal: the point is what is left behind
            forget_person(ws, store, cfg, second["person"], read_version=0, summary="Forgot a person")

    assert [p.person for p in forget_cleanup.read(ws)] == [first["person"]]
    assert len(_lines(ws, store, cfg)) == 1
    assert other_mail.is_file(), "the second person wasn't forgotten"
    assert forget_cleanup.finish(ws, store) == []
    assert not mail.exists()


def test_a_note_both_are_named_in_never_brings_either_back(env, monkeypatch):
    from engine import forget_reach
    from tests.test_person_forget_reach import NAME

    ws, cfg, store = env
    first = _seed(ws, cfg, store)
    second, _ = _other(ws, store)
    shared = ws.root / "evals" / "shared-notes.txt"
    shared.write_text(f"{NAME} and Odalys Fenwright open the gate.\n", encoding="utf-8")
    write = forget_reach.write_whole
    held = {shared}

    def refuse(path, text, **kwargs):
        if path in held:
            raise PermissionError(13, "The file is in use by another program", str(path))
        return write(path, text, **kwargs)

    monkeypatch.setattr(forget_reach, "write_whole", refuse)
    _forget(ws, cfg, store, first)
    _forget(ws, cfg, store, second)
    assert len(_lines(ws, store, cfg)) == 2, "each has the note left to write"

    held.clear()
    assert forget_cleanup.finish(ws, store) == []
    text = shared.read_text(encoding="utf-8")
    assert NAME not in text and "Odalys" not in text and "open the gate" in text


def test_what_an_earlier_version_wrote_down_is_still_finished(env, monkeypatch):
    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    mail = _mail_file(ws)
    with monkeypatch.context() as patched:
        _locked(patched, mail)
        _forget(ws, cfg, store, ids)
    # The file as it was written before each person had an entry of their own: one forget, by itself.
    path = ws.private_dir / forget_cleanup.STATE_FILE
    [only] = json.loads(path.read_text(encoding="utf-8"))["forgets"]
    path.write_text(json.dumps(only), encoding="utf-8")

    [left] = forget_cleanup.unfinished(ws)
    assert left.person == ids["person"]
    assert forget_cleanup.finish(ws, store) == []
    assert not mail.exists() and not path.exists()


def test_forgetting_a_person_deletes_the_opened_copies_of_the_files_that_go_with_them(env, monkeypatch):
    from engine import kept_files

    ws, cfg, store = env
    ids = _seed(ws, cfg, store)
    digest = ids["bytes"].name
    [file] = [f for f in store.read().list("file") if f.data["sha256"] == digest]
    opened = []
    kept_files.open_kept(store, ws.private_dir, file.id, opened.append, opened.append)
    path = opened[0]
    path.write_bytes(b"edited by the person")

    with monkeypatch.context() as patched:
        _locked(patched, path)
        _forget(ws, cfg, store, ids)
        assert path.is_file()
        [line] = _lines(ws, store, cfg)
        assert line.count == 1

    assert forget_cleanup.finish(ws, store) == []
    assert not path.exists() and forget_cleanup.read(ws) == []
