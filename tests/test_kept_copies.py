"""The copies that still hold a person who was forgotten: the forget names every one, a fresh copy can take their place,
and the ones a restore or the synced folder set aside go by the same rule as other copies made before a change."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from engine import app_update, backup, kept_copies, restore_in_app, updating
from engine.kept_copies import AWAY, BEFORE, DAILY, HANDOVER, RESTORE, UPDATE
from engine.workspace import init_workspace

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
NAME = "Marlowe Quillfeather"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False)
    ws.private_dir.mkdir(exist_ok=True)
    offsite = tmp_path / "offsite"
    offsite.mkdir()
    (ws.config_dir / "storage.yaml").write_text(
        f"version: 1\nbackups:\n  targets:\n    - path: {offsite}\n      label: The drive\n", encoding="utf-8"
    )
    return ws, ws.config(env={}), offsite


def aside(ws, at: datetime, kind=RESTORE, done=True):
    """What a restore or the synced folder set aside at that moment."""
    stamp = at.strftime("%Y%m%dT%H%M%S%fZ")
    if kind == HANDOVER:
        path = ws.private_dir / "handover-backups" / f"{stamp}-before-load.db"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"a database")
        return path
    path = ws.private_dir / restore_in_app.KEPT / stamp
    path.mkdir(parents=True)
    if done:
        (path / restore_in_app.DONE).write_text("{}", encoding="utf-8")
    return path


def by_kind(found):
    return {(g.kind, g.place): g for g in found}


def test_every_place_and_kind_of_copy_is_named_with_its_days_and_when_the_last_goes(env):
    ws, cfg, offsite = env
    for days in (3, 2):
        backup.run_everywhere(ws, cfg, NOW - timedelta(days=days))
    backup.local_backup_before(ws, now=NOW - timedelta(days=1))
    aside(ws, NOW - timedelta(days=9))
    aside(ws, NOW - timedelta(days=8), HANDOVER)
    updating.copy_database(ws, "0.1.0")
    found = by_kind(kept_copies.groups(ws, cfg))
    settings = cfg.storage.backups
    last = NOW - timedelta(days=2)
    for place, keep in (("The drive", settings.keep), ("", settings.local_keep)):
        daily = found[DAILY, place]
        assert [m[:10] for m in daily.made] == ["2026-12-17", "2026-12-18"]
        assert datetime.fromisoformat(daily.until) == last + timedelta(hours=keep * settings.every_hours)
    assert [m[:10] for m in found[BEFORE, ""].made] == ["2026-12-19"] and found[BEFORE, ""].until is None
    assert [m[:10] for m in found[RESTORE, ""].made] == ["2026-12-11"]
    assert [m[:10] for m in found[HANDOVER, ""].made] == ["2026-12-12"]
    assert (UPDATE, "") in found
    # A place that isn't connected is named too: what it holds can't be looked at.
    shutil.rmtree(offsite)
    assert (AWAY, "The drive") in by_kind(kept_copies.groups(ws, cfg))


def test_what_a_restore_or_the_synced_folder_set_aside_goes_by_the_rule_of_copies_before_a_change(env):
    ws, cfg, _offsite = env
    keep = cfg.storage.backups.before_keep
    for kind in (RESTORE, HANDOVER):
        for days in range(keep + 2):
            aside(ws, NOW - timedelta(days=100 + days), kind)
    unfinished = aside(ws, NOW - timedelta(days=300), done=False)
    backup.run_local(ws, cfg.storage.backups, NOW)
    left = kept_copies.set_aside(ws)
    for kind in (RESTORE, HANDOVER):
        days = sorted((NOW - a.made_at).days for a in left if a.kind == kind)
        assert days == [100 + n for n in range(keep)]  # the newest of each kind
    assert unfinished.is_dir()  # a swap that never finished still holds the person's files


def test_a_copy_set_aside_stays_until_a_daily_one_of_its_day_would_be_gone(env):
    """The day the person was told is never brought forward by the rule."""
    ws, cfg, _offsite = env
    settings = cfg.storage.backups
    oldest = max(settings.keep, settings.local_keep) * settings.every_hours
    made = [aside(ws, NOW - timedelta(hours=oldest - 1, minutes=n)) for n in range(settings.before_keep + 3)]
    backup.run_local(ws, settings, NOW)
    assert all(p.is_dir() for p in made)
    backup.run_local(ws, settings, NOW + timedelta(hours=2))
    assert len(kept_copies.set_aside(ws)) == settings.before_keep


def test_a_fresh_copy_takes_the_place_of_every_older_one(env):
    ws, cfg, offsite = env
    backup.run_everywhere(ws, cfg, NOW - timedelta(days=2))
    backup.local_backup_before(ws, now=NOW - timedelta(days=1))
    aside(ws, NOW - timedelta(days=9))
    aside(ws, NOW - timedelta(days=8), HANDOVER)
    updating.copy_database(ws, "0.1.0")
    theirs = offsite / "another-workspace-20261201-080000"
    theirs.mkdir()
    assert kept_copies.renew(ws, cfg, NOW) == []
    assert sorted(p.name for p in offsite.iterdir()) == [theirs.name, "ws-20261220-090000"]
    assert [p.name for p in backup.local_folder(ws, cfg.storage.backups).iterdir()] == ["ws-20261220-090000"]
    assert kept_copies.set_aside(ws) == [] and not (ws.private_dir / updating.FOLDER).exists()


def test_a_place_whose_fresh_copy_failed_keeps_its_older_ones_and_is_named(env, monkeypatch):
    ws, cfg, offsite = env
    backup.run_everywhere(ws, cfg, NOW - timedelta(days=2))
    real = backup._write_copy

    def full(ws_, base, *a, **k):
        if base == offsite:
            raise OSError(28, "No space left on device")
        return real(ws_, base, *a, **k)

    monkeypatch.setattr(backup, "_write_copy", full)
    [left] = kept_copies.renew(ws, cfg, NOW)
    assert (left.kind, left.place, [m[:10] for m in left.made]) == (DAILY, "The drive", ["2026-12-18"])
    assert [p.name for p in offsite.iterdir()] == ["ws-20261218-090000"]
    # Nor does anything go when no fresh copy was made anywhere.
    kept = aside(ws, NOW - timedelta(days=9))
    monkeypatch.setattr(backup, "_write_copy", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full")))
    before = sorted(p.name for p in backup.local_folder(ws, cfg.storage.backups).iterdir())
    kept_copies.renew(ws, cfg, NOW + timedelta(days=1))
    assert sorted(p.name for p in backup.local_folder(ws, cfg.storage.backups).iterdir()) == before and kept.is_dir()


def test_the_copy_an_update_may_still_need_stays(env):
    ws, cfg, _offsite = env
    updating.copy_database(ws, "0.1.0")
    (ws.private_dir / app_update.PLAN_FILE).write_text('{"from": "0.1.0", "version": "0.2.0"}', encoding="utf-8")
    left = kept_copies.renew(ws, cfg, datetime.now(UTC) + timedelta(minutes=1))
    assert UPDATE in {g.kind for g in left} and (ws.private_dir / updating.FOLDER).is_dir()


def test_forgetting_a_person_names_the_copies_and_replaces_them_only_when_asked_to(env):
    from api.app import create_app
    from engine.storage import Store

    ws, cfg, offsite = env
    Store(ws.db_path, cfg=cfg).close()
    client = TestClient(create_app(ws, cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    ids = [client.post("/api/people", json={"full_name": n}).json()["id"] for n in (NAME, "Dana Lark")]
    backup.run_everywhere(ws, cfg, datetime.now(UTC) - timedelta(days=1))
    old = {p.name for p in offsite.iterdir()}

    def forget(pid, **more):
        version = client.get(f"/api/record-pages/{pid}", params={"kind": "person"}).json()["version"]
        done = client.post(f"/api/records/person/{pid}/forget", json={"read_version": version, **more})
        assert done.status_code == 200 and done.json()["changeset"], done.text
        return done.json()["copies"]

    listed = client.get(f"/api/records/person/{ids[0]}/forget").json()["copies"]
    assert {(c["kind"], c["place"]) for c in listed} >= {("daily", "The drive"), ("daily", "")}
    assert forget(ids[1]) is None and {p.name for p in offsite.iterdir()} == old
    assert forget(ids[0], renew_copies=True) == []
    [fresh] = offsite.iterdir()
    assert fresh.name not in old and NAME.encode() not in (fresh / "thimbleby.db").read_bytes()
