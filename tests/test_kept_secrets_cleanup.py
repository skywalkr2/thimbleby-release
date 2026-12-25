"""An old kept secret that no setting refers to is removed after `storage.kept_secrets.keep_days`, and removing a
source or an account removes the secrets kept for it, once no Undo points at them any more (F13)."""

from datetime import UTC, datetime, timedelta

import pytest

from engine import kept_secrets
from engine.config import load_config
from engine.config.yaml_edit import set_key
from engine.setup import keep_secret, secret_name
from engine.storage import Store
from tests.test_setup import client, make
from tests.test_typed_secrets import TYPED, _added_with_password, mailbox_kind, new_source, sources

# The settings saves in these tests are stamped with the real clock, so the sweep's clock starts an hour after them,
# past the Undo grace, whatever day the tests run on.
NOW = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)


@pytest.fixture(autouse=True)
def named_places(monkeypatch):
    """The variables these tests name as the place a password is kept: a name nothing is set under is refused."""
    monkeypatch.setenv("MAIL_PASSWORD", "made-up-value")


def set_in_file(ws, name, path, value):
    """Set a key in its settings file, as a person who keeps these only in files does."""
    target = ws.config_dir / f"{name}.yaml"
    target.write_text(set_key(target.read_text(encoding="utf-8"), path, value), encoding="utf-8")


def keys_of(ws):
    folder = ws.private_dir / "keys"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def live(ws):
    return load_config(ws.config_dir, env={})


def sweep(ws, cfg, now):
    store = Store(ws.db_path, cfg=cfg)
    try:
        return kept_secrets.sweep(ws, store, cfg, now)
    finally:
        store.close()


def changed_password(c, api, fingerprint, value="other-secret"):
    done = c.post(f"{api}/watch/sources/work-mail", json={"secrets": {"password": value}, "fingerprint": fingerprint})
    assert done.status_code == 200, done.text
    return done.json()


def test_the_settings_for_keeping_old_secrets_have_defaults_and_descriptions(tmp_path):
    ws, cfg, store = make(tmp_path)
    store.close()
    kept = cfg.storage.kept_secrets
    assert (kept.keep_days, kept.undo_grace_minutes) == (30, 10)
    from engine.settings import describe

    # Housekeeping intervals are kept only in files: their key, default and description stay, and no screen lists them.
    shown = {s.key for s in describe(cfg)}
    for name in ("keep_days", "undo_grace_minutes"):
        assert f"storage.kept_secrets.{name}" not in shown
        assert type(kept).model_fields[name].description


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_an_old_kept_secret_nothing_refers_to_is_removed_after_the_configured_days(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    first = secret_name("source", "work-mail", "password")
    changed_password(c, api, added["fingerprint"])
    assert keys_of(ws) == [first, first + "-2"]
    cfg = live(ws)
    # Just replaced: an Undo may still point at the old one, and it hasn't waited the days.
    assert sweep(ws, cfg, NOW + timedelta(minutes=1)) == []
    assert sweep(ws, cfg, NOW + timedelta(days=29)) == []
    assert keys_of(ws) == [first, first + "-2"]
    removed = sweep(ws, cfg, NOW + timedelta(days=31))
    assert removed == [first]
    assert keys_of(ws) == [first + "-2"], "the one the source uses is never removed"
    assert sweep(ws, cfg, NOW + timedelta(days=90)) == []


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_the_days_are_a_setting(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    first = secret_name("source", "work-mail", "password")
    changed_password(c, api, added["fingerprint"])
    set_in_file(ws, "storage", ["kept_secrets", "keep_days"], 2)
    cfg = live(ws)
    sweep(ws, cfg, NOW)
    assert sweep(ws, cfg, NOW + timedelta(days=3)) == [first]


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_secret_the_settings_still_name_is_never_removed_however_old(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    _added_with_password(c, api)
    name = secret_name("source", "work-mail", "password")
    cfg = live(ws)
    sweep(ws, cfg, NOW)
    assert sweep(ws, cfg, NOW + timedelta(days=400)) == []
    assert keys_of(ws) == [name]


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_undo_restoring_an_old_secret_finds_it_while_it_still_points_there(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    first = secret_name("source", "work-mail", "password")
    done = changed_password(c, api, added["fingerprint"])
    cfg = live(ws)
    # An old save whose Undo is still on offer: the sweep waits, however many days the setting says.
    cfg.storage.kept_secrets.keep_days = 1
    assert sweep(ws, cfg, datetime.now(UTC) + timedelta(minutes=2)) == []
    undo = {c_["key"]: c_["before"] for c_ in done["changes"]}
    back = c.post(f"{api}/settings", json={"changes": undo, "reset": [], "fingerprint": done["fingerprint"]})
    assert back.status_code == 200
    assert next(s for s in sources(ws) if s.id == "work-mail").settings["password"].endswith(first)
    assert (ws.private_dir / "keys" / first).read_text(encoding="utf-8").strip() == TYPED


def test_a_file_the_app_did_not_keep_for_a_setting_is_never_swept(tmp_path):
    ws, cfg, store = make(tmp_path)
    store.close()
    folder = ws.private_dir / "keys"
    folder.mkdir(parents=True)
    token = folder / "sign-in-mail--ada-example-com.json"
    token.write_text("{}", encoding="utf-8")
    keep_secret(ws, "unrelated-secret", TYPED)
    assert sweep(ws, cfg, NOW) == []
    removed = sweep(ws, cfg, NOW + timedelta(days=60))
    assert removed == ["unrelated-secret"] and token.exists()


def test_the_backup_key_is_never_swept_because_older_backups_need_it(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    first = c.post(f"{api}/backup-key", json={"value": "first-backup-key", "fingerprint": fp})
    assert first.status_code == 200, first.text
    second = c.post(
        f"{api}/backup-key", json={"value": "second-backup-key", "fingerprint": first.json()["fingerprint"]}
    )
    assert second.status_code == 200, second.text
    assert len(keys_of(ws)) == 2
    cfg = live(ws)
    sweep(ws, cfg, NOW)
    assert sweep(ws, cfg, NOW + timedelta(days=400)) == []
    assert len(keys_of(ws)) == 2


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_removes_its_kept_secrets_once_no_undo_points_at_them_and_says_so(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    name = secret_name("source", "work-mail", "password")
    removed = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": added["fingerprint"]})
    assert removed.status_code == 200, removed.text
    body = removed.json()
    # The Undo of the removal brings the source back with its password, so the file waits for the Undo to run out.
    assert (body["kept_secrets_going"], body["kept_secrets_undo_minutes"]) == (1, 10)
    assert keys_of(ws) == [name]
    cfg = live(ws)
    assert sweep(ws, cfg, datetime.now(UTC) + timedelta(minutes=5)) == []
    assert sweep(ws, cfg, datetime.now(UTC) + timedelta(minutes=11)) == [name]
    assert keys_of(ws) == []


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_undoing_the_removal_of_a_source_cancels_the_removal_of_its_secrets(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    name = secret_name("source", "work-mail", "password")
    removed = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": added["fingerprint"]}).json()
    undo = {c_["key"]: c_["before"] for c_ in removed["changes"]}
    assert (
        c.post(
            f"{api}/settings", json={"changes": undo, "reset": [], "fingerprint": removed["fingerprint"]}
        ).status_code
        == 200
    )
    cfg = live(ws)
    assert sweep(ws, cfg, datetime.now(UTC) + timedelta(days=90)) == []
    assert keys_of(ws) == [name]


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_with_no_grace_a_removed_sources_secrets_go_at_once(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    set_in_file(ws, "storage", ["kept_secrets", "undo_grace_minutes"], 0)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    removed = c.post(
        f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fingerprint, "delete_sign_in": True}
    ).json()
    assert removed["kept_secrets_going"] == 1 and keys_of(ws) == []


@pytest.mark.usefixtures("services_answer")
def test_removing_an_ai_account_removes_every_key_kept_for_it_after_the_grace(tmp_path):
    from engine.setup import known_endpoints

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = next(k for k in known_endpoints() if k["needs_key"] and k["base_url"])
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/ai/accounts",
        json={
            "name": "mine",
            "adapter": kind["adapter"],
            "endpoint": kind["id"],
            "base_url": kind["base_url"],
            "key": "first-key",
            "models": {"everyday": "a-model"},
            "use": {"routine": "everyday"},
            "fingerprint": fp,
        },
    ).json()
    changed = c.post(f"{api}/ai/accounts/mine", json={"key": "second-key", "fingerprint": added["fingerprint"]}).json()
    assert keys_of(ws) == ["mine", "mine-2"]
    removed = c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": changed["fingerprint"]}).json()
    assert removed["kept_secrets_going"] == 2 and removed["kept_secrets_undo_minutes"] == 10
    cfg = live(ws)
    assert sweep(ws, cfg, datetime.now(UTC) + timedelta(minutes=2)) == []
    assert sorted(sweep(ws, cfg, datetime.now(UTC) + timedelta(minutes=12))) == ["mine", "mine-2"]
    assert keys_of(ws) == []


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_something_with_nothing_kept_says_nothing_about_secrets(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    given = new_source(mailbox_kind(c, api), "Other")
    given["settings"] = {**given["settings"], "password": "env:MAIL_PASSWORD"}
    added = c.post(f"{api}/watch/sources", json={**given, "fingerprint": fp})
    assert added.status_code == 200, added.text
    added = added.json()
    removed = c.post(f"{api}/watch/sources/other/remove", json={"fingerprint": added["fingerprint"]}).json()
    assert removed["kept_secrets_going"] is None


def test_the_worker_sweeps_kept_secrets_on_its_own_schedule(tmp_path):
    from engine.worker import Events, Worker

    ws, cfg, store = make(tmp_path)
    keep_secret(ws, "stale-secret", TYPED)
    clock = {"now": NOW}
    worker = Worker(ws, store, cfg, Events(), now=lambda: clock["now"])
    assert worker.sweep_kept_secrets_if_due() == []
    clock["now"] = NOW + timedelta(days=40)
    assert worker.sweep_kept_secrets_if_due() == ["stale-secret"]


def _source_with_password_and_grace(tmp_path, minutes):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    _added_with_password(c, api)
    set_in_file(ws, "storage", ["kept_secrets", "undo_grace_minutes"], minutes)
    return ws, c, api, c.get(f"{api}/settings").json()["fingerprint"]


def _listed(c, api):
    return [s["id"] for s in c.get(f"{api}/watch").json()]


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_with_no_grace_and_a_kept_secret_without_a_yes_is_refused_and_changes_nothing(tmp_path):
    ws, c, api, fp = _source_with_password_and_grace(tmp_path, 0)
    refused = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fp})
    assert refused.status_code == 428, refused.text
    assert "deletes its saved sign-in" in refused.json()["detail"]
    assert "work-mail" in _listed(c, api) and len(keys_of(ws)) == 1
    assert c.get(f"{api}/settings").json()["fingerprint"] == fp


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_with_no_grace_and_the_yes_removes_it_and_deletes_the_secret(tmp_path):
    ws, c, api, fp = _source_with_password_and_grace(tmp_path, 0)
    done = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fp, "delete_sign_in": True})
    assert done.status_code == 200, done.text
    assert "work-mail" not in _listed(c, api) and keys_of(ws) == []


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_with_no_grace_and_nothing_kept_needs_no_yes(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    given = new_source(mailbox_kind(c, api), "Other")
    given["settings"] = {**given["settings"], "password": "env:MAIL_PASSWORD"}
    added = c.post(f"{api}/watch/sources", json={**given, "fingerprint": fp}).json()
    set_in_file(ws, "storage", ["kept_secrets", "undo_grace_minutes"], 0)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    assert added["fingerprint"] != ""
    assert c.post(f"{api}/watch/sources/other/remove", json={"fingerprint": fp}).status_code == 200


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_with_a_grace_period_needs_no_yes_and_keeps_the_secret_for_undo(tmp_path):
    ws, c, api, fp = _source_with_password_and_grace(tmp_path, 10)
    done = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fp})
    assert done.status_code == 200, done.text
    assert "work-mail" not in _listed(c, api) and len(keys_of(ws)) == 1


def _account_with_key_and_grace(tmp_path, minutes):
    from engine.setup import known_endpoints

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = next(k for k in known_endpoints() if k["needs_key"] and k["base_url"])
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/ai/accounts",
        json={
            "name": "mine",
            "adapter": kind["adapter"],
            "endpoint": kind["id"],
            "base_url": kind["base_url"],
            "key": "first-key",
            "models": {"everyday": "a-model"},
            "use": {"routine": "everyday"},
            "fingerprint": fp,
        },
    )
    assert added.status_code == 200, added.text
    set_in_file(ws, "storage", ["kept_secrets", "undo_grace_minutes"], minutes)
    return ws, c, api, c.get(f"{api}/settings").json()["fingerprint"]


def test_removing_an_account_with_no_grace_and_a_kept_key_without_a_yes_is_refused_and_changes_nothing(tmp_path):
    ws, c, api, fp = _account_with_key_and_grace(tmp_path, 0)
    refused = c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": fp})
    assert refused.status_code == 428, refused.text
    assert keys_of(ws) == ["mine"]
    assert c.get(f"{api}/settings").json()["fingerprint"] == fp


def test_removing_an_account_with_no_grace_and_the_yes_removes_it_and_deletes_the_key(tmp_path):
    ws, c, api, fp = _account_with_key_and_grace(tmp_path, 0)
    done = c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": fp, "delete_sign_in": True})
    assert done.status_code == 200, done.text
    assert keys_of(ws) == []


def test_removing_an_account_with_a_grace_period_needs_no_yes_and_keeps_the_key_for_undo(tmp_path):
    ws, c, api, fp = _account_with_key_and_grace(tmp_path, 10)
    assert c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": fp}).status_code == 200
    assert keys_of(ws) == ["mine"]


def _watch_the_index(ws, monkeypatch):
    """Records, at the check, the settings save and letting go, whether the index of kept secrets is held, so that no
    sign-in can be kept for what is being removed in between: another thread tries to take it without waiting."""
    import threading

    from engine import settings, state_file

    seen: dict[str, bool] = {}

    def held() -> bool:
        lock = state_file._LOCKS.get(str(kept_secrets._path(ws).absolute()))
        if lock is None:
            return False
        free: list[bool] = []

        def attempt() -> None:
            got = lock.acquire(blocking=False)
            free.append(got)
            if got:
                lock.release()

        other = threading.Thread(target=attempt)
        other.start()
        other.join()
        return not free[0]

    def watching(step, fn):
        def wrapped(*args, **kwargs):
            seen[step] = held()
            return fn(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(kept_secrets, "would_go", watching("check", kept_secrets.would_go))
    monkeypatch.setattr(settings, "save", watching("save", settings.save))
    monkeypatch.setattr(kept_secrets, "release", watching("let go", kept_secrets.release))
    return seen


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_removing_a_source_holds_the_kept_secrets_from_the_check_to_letting_them_go(tmp_path, monkeypatch):
    ws, c, api, fp = _source_with_password_and_grace(tmp_path, 10)
    seen = _watch_the_index(ws, monkeypatch)
    assert c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fp}).status_code == 200
    assert seen == {"check": True, "save": True, "let go": True}


def test_removing_an_account_holds_the_kept_secrets_from_the_check_to_letting_them_go(tmp_path, monkeypatch):
    ws, c, api, fp = _account_with_key_and_grace(tmp_path, 10)
    seen = _watch_the_index(ws, monkeypatch)
    assert c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": fp}).status_code == 200
    assert seen == {"check": True, "save": True, "let go": True}


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_the_kept_secrets_lock_is_never_asked_for_while_a_settings_save_holds_its_own(tmp_path, monkeypatch):
    """One lock order everywhere: the index of kept secrets first, then the settings save's lock. A path that held the
    save's lock and then waited for the index could deadlock with a removal, which holds the index around its save."""
    from engine import settings

    asked_while_saving: list[str] = []
    taken: list[str] = []
    real = kept_secrets.changing

    def watched(path):
        taken.append(str(path))
        if settings._SAVING.locked():
            asked_while_saving.append(str(path))
        return real(path)

    monkeypatch.setattr(kept_secrets, "changing", watched)
    ws, c, api, fp = _source_with_password_and_grace(tmp_path, 0)
    done = c.post(f"{api}/watch/sources/work-mail/remove", json={"fingerprint": fp, "delete_sign_in": True})
    assert done.status_code == 200, done.text
    ws, c, api, fp = _account_with_key_and_grace(tmp_path / "account", 0)
    done = c.post(f"{api}/ai/accounts/mine/remove", json={"fingerprint": fp, "delete_sign_in": True})
    assert done.status_code == 200, done.text
    assert taken, "the removals took the kept secrets' lock"
    assert asked_while_saving == []


def _would_go_setup(tmp_path, minutes, *, forever=False, kept=True):
    ws, cfg, store = make(tmp_path)
    store.close()
    if kept:
        keep_secret(ws, "kept-one", TYPED)
        kept_secrets.record(ws, "kept-one", owner="source:x", forever=forever)
    set_in_file(ws, "storage", ["kept_secrets", "undo_grace_minutes"], minutes)
    return ws, live(ws)


def test_would_go_counts_a_kept_secret_only_when_there_is_no_grace_and_it_is_not_kept_forever(tmp_path):
    ws, cfg = _would_go_setup(tmp_path, 0)
    assert kept_secrets.would_go(ws, cfg, owner="source:x") == 1


def test_would_go_is_zero_with_nothing_kept(tmp_path):
    ws, cfg = _would_go_setup(tmp_path, 0, kept=False)
    assert kept_secrets.would_go(ws, cfg, owner="source:x") == 0


def test_would_go_is_zero_while_undo_has_a_grace_period(tmp_path):
    ws, cfg = _would_go_setup(tmp_path, 10)
    assert kept_secrets.would_go(ws, cfg, owner="source:x") == 0


def test_would_go_is_zero_for_a_secret_kept_forever(tmp_path):
    ws, cfg = _would_go_setup(tmp_path, 0, forever=True)
    assert kept_secrets.would_go(ws, cfg, owner="source:x") == 0


def test_a_secret_only_the_running_settings_name_is_never_removed(tmp_path):
    ws, cfg, store = make(tmp_path)
    store.close()
    name = secret_name("backup", "key", "kept")
    reference = keep_secret(ws, name, TYPED)
    assert name in keys_of(ws) and keys_of(ws) == [name]
    # Nothing in any settings file names it; the running settings do, by an environment variable.
    running = load_config(ws.config_dir, env={"THIMBLEBY__STORAGE__BACKUPS__ENCRYPT": reference})
    assert name in kept_secrets.referenced(ws, running)
    assert sweep(ws, running, NOW) == [] and sweep(ws, running, NOW + timedelta(days=400)) == []
    assert keys_of(ws) == [name]
    # With nothing naming it, the same secret does go after the days.
    idle = live(ws)
    assert name not in kept_secrets.referenced(ws, idle)
