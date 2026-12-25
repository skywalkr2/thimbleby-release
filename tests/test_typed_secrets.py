"""A password, key or private address typed on the screen is kept in the workspace's private keys folder on this
computer, and the setting holds only where it is kept. A hosted app refuses it, and it never lands in the settings, the
ledger or an answer."""

import logging
import stat
from pathlib import Path

import pytest
import yaml

from engine.config import load_config
from engine.secrets import resolve_secret
from engine.setup import keep_secret, kept_here, secret_name
from tests.conftest import DEMO_B
from tests.test_setup import client, make

#: What a test types where a secret goes. Written so no scan takes it for a real one.
TYPED = "typed-" + "secret-value-1"

#: The names of variables the tests give as where a secret is kept. A name is taken only when a secret is set under it
#: in the app's environment, so the tests that give one set it first (`named`).
NAMED = ("MY_KEY", "HOSTED_KEY", "BACKUP_KEY", "SOME_KEY", "OTHER_KEY")


@pytest.fixture
def named(monkeypatch):
    for name in NAMED:
        monkeypatch.setenv(name, "set-for-" + name.lower())


def mailbox_kind(c, api):
    return next(k for k in c.get(f"{api}/watch/kinds").json() if k["name"] == "mailbox")


def new_source(kind, label="Work mail"):
    return {"connector": kind["name"], "label": label, "settings": {"host": "mail.example.com", "user": "ada"}}


def sources(ws):
    return load_config(ws.config_dir, env={}).watch.sources


def source_ids(ws):
    return {s.id for s in sources(ws)}


def everywhere_but_the_keys(ws, text):
    """Every file under the workspace outside the keys folder that holds the text."""
    keys = (ws.private_dir / "keys").resolve()
    return [
        p
        for p in ws.root.rglob("*")
        if p.is_file() and keys not in p.resolve().parents and text.encode() in p.read_bytes()
    ]


def test_a_kinds_form_marks_the_settings_that_hold_a_secret(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    items = {i["key"]: i for i in mailbox_kind(c, api)["items"]}
    assert items["password"]["secret"] is True
    assert items["host"]["secret"] is False and items["user"]["secret"] is False
    calendar = next(k for k in c.get(f"{api}/watch/kinds").json() if k["name"] == "calendar")
    assert {i["key"]: i["secret"] for i in calendar["items"]}["address"] is True


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_pasted_password_is_kept_in_a_private_file_and_only_the_reference_is_written(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/watch/sources",
        json={**new_source(mailbox_kind(c, api)), "secrets": {"password": TYPED}, "fingerprint": fingerprint},
    )
    assert added.status_code == 200, added.text
    assert TYPED not in added.text
    kept = ws.private_dir / "keys" / secret_name("source", "work-mail", "password")
    assert kept.read_text(encoding="utf-8").strip() == TYPED
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    source = next(s for s in sources(ws) if s.id == "work-mail")
    assert source.settings["password"] == f"file:{kept.resolve()}"
    assert everywhere_but_the_keys(ws, TYPED) == []
    # The list says where it is read from, never what it is.
    listed = next(s for s in c.get(f"{api}/watch").json() if s["id"] == "work-mail")
    assert listed["secrets"] == [{"field": "password", "where": "kept", "name": None}]
    assert TYPED not in c.get(f"{api}/settings").text


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_changed_password_is_kept_beside_the_old_one_and_a_reference_the_person_names_is_left_as_it_is(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MAIL_PASSWORD", "made-up-value")
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/watch/sources",
        json={**new_source(mailbox_kind(c, api)), "secrets": {"password": TYPED}, "fingerprint": fingerprint},
    )
    again = TYPED + "-again"
    changed = c.post(
        f"{api}/watch/sources/work-mail",
        json={"secrets": {"password": again}, "fingerprint": added.json()["fingerprint"]},
    )
    assert changed.status_code == 200, changed.text
    first = ws.private_dir / "keys" / secret_name("source", "work-mail", "password")
    kept = first.with_name(first.name + "-2")
    assert kept.read_text(encoding="utf-8").strip() == again and first.read_text(encoding="utf-8").strip() == TYPED
    source = next(s for s in sources(ws) if s.id == "work-mail")
    assert source.settings["host"] == "mail.example.com" and source.settings["password"] == f"file:{kept.resolve()}"
    # Giving where it is kept instead changes the reference, and says so on the list.
    instead = c.post(
        f"{api}/watch/sources/work-mail",
        json={
            "settings": {**source.settings, "password": "env:MAIL_PASSWORD"},
            "fingerprint": changed.json()["fingerprint"],
        },
    )
    assert instead.status_code == 200, instead.text
    listed = next(s for s in c.get(f"{api}/watch").json() if s["id"] == "work-mail")
    assert listed["secrets"] == [{"field": "password", "where": "env", "name": "MAIL_PASSWORD"}]
    assert not kept_here(ws, "env:MAIL_PASSWORD")


def test_a_calendars_private_address_can_be_pasted_too(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    address = "https" + "://calendar.example.com/private/abc.ics"
    added = c.post(
        f"{api}/watch/sources",
        json={"connector": "calendar", "label": "Team", "secrets": {"address": address}, "fingerprint": fingerprint},
    )
    assert added.status_code == 200, added.text
    assert address not in added.text and everywhere_but_the_keys(ws, address) == []
    assert (ws.private_dir / "keys" / "source-team-address").read_text(encoding="utf-8").strip() == address


def test_a_hosted_app_refuses_a_pasted_secret(tmp_path):
    ws, cfg, store = make(tmp_path)
    update = {"mode": "hosted", "public_url": "https" + "://app.example.com"}
    cfg = cfg.__class__(files={**cfg.files, "server": cfg.server.model_copy(update=update)}, sources={})
    c, api = client(ws, cfg, store)
    before = source_ids(ws)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    refused = c.post(
        f"{api}/watch/sources",
        json={**new_source(mailbox_kind(c, api)), "secrets": {"password": TYPED}, "fingerprint": fingerprint},
    )
    assert refused.status_code == 400 and "can't be pasted" in refused.json()["detail"]
    assert TYPED not in refused.text and not (ws.private_dir / "keys").exists()
    assert source_ids(ws) == before


@pytest.mark.parametrize(
    ("secrets", "settings", "why"),
    [
        ({"host": TYPED}, {"user": "ada"}, "isn't a setting this kind of source keeps secret"),
        ({"nothing": TYPED}, {"user": "ada"}, "isn't a setting this kind of source keeps secret"),
        ({"password": "   "}, {"user": "ada"}, "Type or paste it"),
        ({"password": TYPED}, {"user": "ada", "password": "env:SOME_NAME"}, "not both"),
    ],
)
def test_a_pasted_value_for_a_setting_that_is_not_secret_or_given_twice_is_refused(tmp_path, secrets, settings, why):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    before = source_ids(ws)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    body = {
        "connector": "mailbox",
        "label": "Work mail",
        "settings": {"host": "mail.example.com", **settings},
        "secrets": secrets,
        "fingerprint": fingerprint,
    }
    refused = c.post(f"{api}/watch/sources", json=body)
    assert refused.status_code == 400 and why in refused.json()["detail"]
    assert TYPED not in refused.text
    assert source_ids(ws) == before and not (ws.private_dir / "keys").exists()


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_source_that_fails_its_checks_leaves_nothing_kept(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    body = {"connector": "mailbox", "label": "Work mail", "settings": {}, "secrets": {"password": TYPED}}
    assert c.post(f"{api}/watch/sources", json={**body, "fingerprint": fingerprint}).status_code == 400
    assert not (ws.private_dir / "keys").exists()
    # A refused save (the settings changed meanwhile) removes a file it made, and keeps one that was already there.
    good = {**body, "settings": {"host": "mail.example.com", "user": "ada"}}
    assert c.post(f"{api}/watch/sources", json={**good, "fingerprint": "stale"}).status_code == 409
    assert not (ws.private_dir / "keys" / "source-work-mail-password").exists()


def test_keeping_a_secret_names_its_file_safely_and_knows_its_own(tmp_path):
    ws, _cfg, store = make(tmp_path)
    store.close()
    assert secret_name("source", "Work Mail", "auth.password") == "source-work-mail-auth-password"
    reference = keep_secret(ws, "source-x-password", TYPED)
    assert kept_here(ws, reference) and not kept_here(ws, "file:/somewhere/else") and not kept_here(ws, None)
    with pytest.raises(Exception, match="lowercase letters"):
        keep_secret(ws, "../escape", TYPED)


def _added_with_password(c, api):
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/watch/sources",
        json={**new_source(mailbox_kind(c, api)), "secrets": {"password": TYPED}, "fingerprint": fingerprint},
    )
    assert added.status_code == 200, added.text
    return added.json(), fingerprint


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_refused_save_leaves_the_kept_password_and_the_settings_as_they_were(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    _, stale = _added_with_password(c, api)
    before = next(s for s in sources(ws) if s.id == "work-mail").settings["password"]
    refused = c.post(f"{api}/watch/sources/work-mail", json={"secrets": {"password": "other"}, "fingerprint": stale})
    assert refused.status_code == 409
    assert next(s for s in sources(ws) if s.id == "work-mail").settings["password"] == before
    kept = sorted(p.name for p in (ws.private_dir / "keys").iterdir())
    assert kept == [secret_name("source", "work-mail", "password")]
    assert (ws.private_dir / "keys" / kept[0]).read_text(encoding="utf-8").strip() == TYPED


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_undoing_a_password_change_brings_back_the_password_that_worked(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    added, _ = _added_with_password(c, api)
    before = next(s for s in sources(ws) if s.id == "work-mail").settings["password"]
    changed = c.post(
        f"{api}/watch/sources/work-mail", json={"secrets": {"password": "other"}, "fingerprint": added["fingerprint"]}
    )
    assert changed.status_code == 200, changed.text
    undo = {"changes": {}, "reset": [], "fingerprint": changed.json()["fingerprint"]}
    for change in changed.json()["changes"]:
        undo["changes"][change["key"]] = change["before"]
    assert c.post(f"{api}/settings", json=undo).status_code == 200
    restored = next(s for s in sources(ws) if s.id == "work-mail").settings["password"]
    assert restored == before
    assert Path(restored.removeprefix("file:")).read_text(encoding="utf-8").strip() == TYPED


# ---- an add-on's own secrets ----------------------------------------------------------------------------------------

ADDON = "keyed"
ADDON_SECRETS = ["api-key", "client-secret"]
ADDON_MANIFEST = {
    "name": ADDON,
    "version": "0.1.0",
    "plugin_api": ">=0.3,<0.4",
    "description": "An add-on that needs two secrets",
    "entry": "fixture:register",
    "config_schema": "fixture:Config",
    "provides": {},
    "requires": {"secrets": ADDON_SECRETS},
}
ADDON_CODE = """
from engine.plugin_api import Settings

class Config(Settings):
    pass

def register(registrar):
    pass
"""


def addon_workspace(tmp_path, hosted=False):
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    folder = ws.root / "plugins" / ADDON
    folder.mkdir(parents=True)
    (folder / "fixture.py").write_text(ADDON_CODE, encoding="utf-8")
    (folder / "plugin.yaml").write_text(yaml.safe_dump(ADDON_MANIFEST), encoding="utf-8")
    file = ws.config_dir / "workspace.yaml"
    settings = yaml.safe_load(file.read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], ADDON]
    file.write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    if hosted:
        update = {"mode": "hosted", "public_url": "https" + "://app.example.com"}
        cfg = cfg.__class__(files={**cfg.files, "server": cfg.server.model_copy(update=update)}, sources={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def addon_url(api, name):
    return f"{api}/addons/{ADDON}/secrets/{name}"


def fingerprint_of(c, api):
    return c.get(f"{api}/settings").json()["fingerprint"]


def addon_secret_state(c, api):
    listed = next(a for a in c.get(f"{api}/addon-secrets").json() if a["plugin"] == ADDON)
    return {s["secret"]: (s["where"], s["name"]) for s in listed["secrets"]}


def workspace_secrets(ws):
    return load_config(ws.config_dir, env={}).workspace.plugins.secrets.get(ADDON, {})


def test_an_addon_lists_the_secrets_it_declares_and_where_each_is_read_from(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    assert addon_secret_state(c, api) == {"api-key": ("none", None), "client-secret": ("none", None)}


def test_an_addons_secret_typed_on_the_screen_is_kept_privately_and_only_the_reference_is_written(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    done = c.post(addon_url(api, "api-key"), json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    assert TYPED not in done.text
    kept = ws.private_dir / "keys" / secret_name("addon", ADDON, "api-key")
    assert kept.read_text(encoding="utf-8").strip() == TYPED
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    assert workspace_secrets(ws) == {"api-key": f"file:{kept.resolve()}"}
    assert everywhere_but_the_keys(ws, TYPED) == []
    assert addon_secret_state(c, api) == {"api-key": ("kept", None), "client-secret": ("none", None)}
    assert TYPED not in c.get(f"{api}/settings").text and TYPED not in c.get(f"{api}/addon-secrets").text
    # The add-on reads it back through the core, as it would a reference the person wrote by hand.
    assert resolve_secret(workspace_secrets(ws)["api-key"]) == TYPED


def test_typing_one_secret_leaves_the_add_ons_other_secrets_as_they_were(tmp_path, named):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    first = c.post(addon_url(api, "api-key"), json={"reference": "MY_KEY", "fingerprint": fingerprint_of(c, api)})
    assert first.status_code == 200, first.text
    second = c.post(addon_url(api, "client-secret"), json={"value": TYPED, "fingerprint": first.json()["fingerprint"]})
    assert second.status_code == 200, second.text
    held = workspace_secrets(ws)
    assert held["api-key"] == "env:MY_KEY" and held["client-secret"].startswith("file:")
    assert addon_secret_state(c, api) == {"api-key": ("env", "MY_KEY"), "client-secret": ("kept", None)}


def test_replacing_an_addons_secret_keeps_the_old_file_and_undo_brings_the_old_one_back(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    first = c.post(addon_url(api, "api-key"), json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    again = TYPED + "-again"
    changed = c.post(addon_url(api, "api-key"), json={"value": again, "fingerprint": first.json()["fingerprint"]})
    assert changed.status_code == 200, changed.text
    old = ws.private_dir / "keys" / secret_name("addon", ADDON, "api-key")
    new = old.with_name(old.name + "-2")
    assert old.read_text(encoding="utf-8").strip() == TYPED and new.read_text(encoding="utf-8").strip() == again
    assert workspace_secrets(ws)["api-key"] == f"file:{new.resolve()}"
    undo = {"changes": {c_["key"]: c_["before"] for c_ in changed.json()["changes"]}, "reset": []}
    assert c.post(f"{api}/settings", json={**undo, "fingerprint": changed.json()["fingerprint"]}).status_code == 200
    assert resolve_secret(workspace_secrets(ws)["api-key"]) == TYPED


def test_undoing_the_first_time_an_addons_secret_was_given_takes_it_away_again(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    done = c.post(addon_url(api, "api-key"), json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    changes = done.json()["changes"]
    assert [x["key"] for x in changes] == [f"workspace.plugins.secrets.{ADDON}.api-key"] and changes[0]["was_default"]
    undo = {"changes": {}, "reset": [x["key"] for x in changes], "fingerprint": done.json()["fingerprint"]}
    assert c.post(f"{api}/settings", json=undo).status_code == 200
    assert workspace_secrets(ws).get("api-key") is None
    assert addon_secret_state(c, api)["api-key"] == ("none", None)


def test_an_addon_secret_is_a_typed_value_or_a_place_never_both_nor_neither_nor_one_it_did_not_declare(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    fingerprint = fingerprint_of(c, api)
    both = c.post(addon_url(api, "api-key"), json={"value": TYPED, "reference": "X", "fingerprint": fingerprint})
    neither = c.post(addon_url(api, "api-key"), json={"value": "  ", "fingerprint": fingerprint})
    other = c.post(addon_url(api, "not-declared"), json={"value": TYPED, "fingerprint": fingerprint})
    unknown = c.post(f"{api}/addons/nobody/secrets/api-key", json={"value": TYPED, "fingerprint": fingerprint})
    assert [r.status_code for r in (both, neither)] == [400, 400]
    assert [r.status_code for r in (other, unknown)] == [404, 404]
    assert all(TYPED not in r.text for r in (both, neither, other, unknown))
    assert workspace_secrets(ws) == {} and not (ws.private_dir / "keys").exists()


def test_a_refused_save_of_an_addon_secret_leaves_no_file_behind_and_keeps_the_one_in_use(tmp_path):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    stale = fingerprint_of(c, api)
    first = c.post(addon_url(api, "api-key"), json={"value": TYPED, "fingerprint": stale})
    assert first.status_code == 200
    refused = c.post(addon_url(api, "api-key"), json={"value": "other", "fingerprint": stale})
    assert refused.status_code == 409
    assert sorted(p.name for p in (ws.private_dir / "keys").iterdir()) == [secret_name("addon", ADDON, "api-key")]


def test_a_hosted_app_refuses_a_typed_addon_secret_but_takes_where_it_is_kept(tmp_path, named):
    ws, cfg, store = addon_workspace(tmp_path, hosted=True)
    c, api = client(ws, cfg, store)
    refused = c.post(addon_url(api, "api-key"), json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    assert refused.status_code == 400 and "can't be pasted" in refused.json()["detail"]
    assert TYPED not in refused.text and not (ws.private_dir / "keys").exists() and workspace_secrets(ws) == {}
    given = c.post(
        addon_url(api, "api-key"), json={"reference": "env:HOSTED_KEY", "fingerprint": fingerprint_of(c, api)}
    )
    assert given.status_code == 200, given.text
    assert addon_secret_state(c, api)["api-key"] == ("env", "HOSTED_KEY")


# ---- the backup key -------------------------------------------------------------------------------------------------


def backup_key_state(c, api):
    view = c.get(f"{api}/backup-key").json()
    return view["where"], view["name"]


def encrypt_setting(ws):
    return load_config(ws.config_dir, env={}).storage.backups.encrypt


def test_a_backup_key_typed_on_the_screen_is_kept_privately_and_only_the_reference_is_written(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    assert backup_key_state(c, api) == ("none", None)
    done = c.post(f"{api}/backup-key", json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    assert TYPED not in done.text and done.json()["made"] is None
    kept = ws.private_dir / "keys" / "backup-key"
    assert kept.read_text(encoding="utf-8").strip() == TYPED
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    assert encrypt_setting(ws) == f"file:{kept.resolve()}"
    assert everywhere_but_the_keys(ws, TYPED) == []
    assert backup_key_state(c, api) == ("kept", None)
    assert TYPED not in c.get(f"{api}/settings").text and TYPED not in c.get(f"{api}/backup-key").text


def test_a_backup_key_that_is_too_short_to_protect_anything_is_refused_in_plain_words_and_nothing_is_kept(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    least = cfg.storage.backups.key_min_chars
    short = c.post(f"{api}/backup-key", json={"value": "abc", "fingerprint": fingerprint_of(c, api)})
    assert short.status_code == 400 and f"at least {least} characters" in short.json()["detail"]
    assert "abc" not in short.text
    assert encrypt_setting(ws) == "" and not (ws.private_dir / "keys").exists()
    # A key of the least length is taken, and the minimum is a setting, not a number in the code.
    ok = c.post(f"{api}/backup-key", json={"value": "k" * least, "fingerprint": fingerprint_of(c, api)})
    assert ok.status_code == 200, ok.text


def test_replacing_the_backup_key_keeps_the_old_one_so_older_backups_can_still_be_read(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    first = c.post(f"{api}/backup-key", json={"value": TYPED, "fingerprint": fingerprint_of(c, api)})
    again = TYPED + "-again"
    second = c.post(f"{api}/backup-key", json={"value": again, "fingerprint": first.json()["fingerprint"]})
    assert second.status_code == 200, second.text
    old = ws.private_dir / "keys" / "backup-key"
    new = old.with_name("backup-key-2")
    assert old.read_text(encoding="utf-8").strip() == TYPED and new.read_text(encoding="utf-8").strip() == again
    assert encrypt_setting(ws) == f"file:{new.resolve()}"


def test_a_backup_key_can_be_given_as_a_place_it_is_kept_and_not_both(tmp_path, named):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    both = c.post(
        f"{api}/backup-key",
        json={"value": TYPED, "reference": "X", "make": True, "fingerprint": fingerprint_of(c, api)},
    )
    nothing = c.post(f"{api}/backup-key", json={"fingerprint": fingerprint_of(c, api)})
    assert both.status_code == 400 and nothing.status_code == 400 and TYPED not in both.text
    assert encrypt_setting(ws) == "" and not (ws.private_dir / "keys").exists()
    by_name = c.post(f"{api}/backup-key", json={"reference": "BACKUP_KEY", "fingerprint": fingerprint_of(c, api)})
    assert by_name.status_code == 200, by_name.text
    assert encrypt_setting(ws) == "env:BACKUP_KEY" and backup_key_state(c, api) == ("env", "BACKUP_KEY")


def test_make_one_for_me_keeps_a_strong_key_and_shows_it_once_in_that_answer_only(tmp_path, caplog):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    with caplog.at_level(logging.DEBUG):
        made = c.post(f"{api}/backup-key", json={"make": True, "fingerprint": fingerprint_of(c, api)})
    assert made.status_code == 200, made.text
    key = made.json()["made"]
    assert isinstance(key, str) and len(key) >= 32
    kept = ws.private_dir / "keys" / "backup-key"
    assert kept.read_text(encoding="utf-8").strip() == key and stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert encrypt_setting(ws) == f"file:{kept.resolve()}"
    # Shown once: nothing else the app answers or writes holds it, and the log doesn't.
    assert everywhere_but_the_keys(ws, key) == []
    assert key not in caplog.text
    for later in (f"{api}/settings", f"{api}/backup-key", f"{api}/addon-secrets", f"{api}/watch"):
        assert key not in c.get(later).text
    assert key not in str(made.json()["changes"])
    # A second one is a different key, kept beside the first.
    again = c.post(f"{api}/backup-key", json={"make": True, "fingerprint": made.json()["fingerprint"]})
    assert (
        again.json()["made"] != key
        and (kept.with_name("backup-key-2")).read_text(encoding="utf-8").strip() == again.json()["made"]
    )
    assert kept.read_text(encoding="utf-8").strip() == key


def test_a_hosted_app_refuses_a_typed_or_made_backup_key(tmp_path, named):
    ws, cfg, store = make(tmp_path)
    update = {"mode": "hosted", "public_url": "https" + "://app.example.com"}
    cfg = cfg.__class__(files={**cfg.files, "server": cfg.server.model_copy(update=update)}, sources={})
    c, api = client(ws, cfg, store)
    for body in ({"value": TYPED}, {"make": True}):
        refused = c.post(f"{api}/backup-key", json={**body, "fingerprint": fingerprint_of(c, api)})
        assert refused.status_code == 400 and "can't be pasted" in refused.json()["detail"]
        assert TYPED not in refused.text
    assert not (ws.private_dir / "keys").exists() and encrypt_setting(ws) == ""
    given = c.post(f"{api}/backup-key", json={"reference": "env:BACKUP_KEY", "fingerprint": fingerprint_of(c, api)})
    assert given.status_code == 200, given.text


def test_a_refused_save_of_the_backup_key_leaves_no_file_behind(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    refused = c.post(f"{api}/backup-key", json={"value": TYPED, "fingerprint": "stale"})
    assert refused.status_code == 409
    assert not (ws.private_dir / "keys" / "backup-key").exists()


# ---- the core's own mailbox and calendar ----------------------------------------------------------------------------


@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_the_mailbox_password_and_the_calendars_private_address_are_typed_kept_and_never_written_elsewhere(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    address = "https" + "://calendar.example.com/private/token-9f2.ics"
    mail = c.post(
        f"{api}/watch/sources",
        json={
            **new_source(mailbox_kind(c, api)),
            "secrets": {"password": TYPED},
            "fingerprint": fingerprint_of(c, api),
        },
    )
    assert mail.status_code == 200, mail.text
    calendar = c.post(
        f"{api}/watch/sources",
        json={
            "connector": "calendar",
            "label": "Team",
            "secrets": {"address": address},
            "fingerprint": mail.json()["fingerprint"],
        },
    )
    assert calendar.status_code == 200, calendar.text
    for text in (TYPED, address):
        assert text not in mail.text + calendar.text
        assert everywhere_but_the_keys(ws, text) == []  # the settings, the ledger and the database included
        assert text not in c.get(f"{api}/settings").text + c.get(f"{api}/watch").text
    keys = ws.private_dir / "keys"
    for name, text in (("source-work-mail-password", TYPED), ("source-team-address", address)):
        assert (keys / name).read_text(encoding="utf-8").strip() == text and stat.S_IMODE(
            (keys / name).stat().st_mode
        ) == 0o600
    by_id = {s.id: s for s in sources(ws)}
    assert by_id["work-mail"].settings["password"] == f"file:{(keys / 'source-work-mail-password').resolve()}"
    assert by_id["team"].settings["address"] == f"file:{(keys / 'source-team-address').resolve()}"
    listed = {s["id"]: s["secrets"] for s in c.get(f"{api}/watch").json()}
    assert listed["team"] == [{"field": "address", "where": "kept", "name": None}]


def test_a_calendar_takes_a_typed_address_or_a_file_on_this_computer_not_both(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    address = "https" + "://calendar.example.com/private/token-77.ics"
    both = c.post(
        f"{api}/watch/sources",
        json={
            "connector": "calendar",
            "label": "Team",
            "settings": {"file": str(tmp_path / "team.ics")},
            "secrets": {"address": address},
            "fingerprint": fingerprint_of(c, api),
        },
    )
    assert both.status_code == 400 and address not in both.text
    assert not (ws.private_dir / "keys").exists() and "team" not in source_ids(ws)
    # A file needs no secret, so nothing is kept for it.
    (tmp_path / "team.ics").write_text("BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n", encoding="utf-8")
    file_only = c.post(
        f"{api}/watch/sources",
        json={
            "connector": "calendar",
            "label": "Team",
            "settings": {"file": str(tmp_path / "team.ics")},
            "fingerprint": fingerprint_of(c, api),
        },
    )
    assert file_only.status_code == 200, file_only.text
    assert not (ws.private_dir / "keys").exists()
    # Changing it to a typed address (and away from the file) keeps only the address.
    changed = c.post(
        f"{api}/watch/sources/team",
        json={
            "settings": {"file": ""},
            "secrets": {"address": address},
            "fingerprint": file_only.json()["fingerprint"],
        },
    )
    assert changed.status_code == 200, changed.text
    assert address not in changed.text and everywhere_but_the_keys(ws, address) == []
    assert (ws.private_dir / "keys" / "source-team-address").read_text(encoding="utf-8").strip() == address


# ---- a key pasted where only a place is taken is refused, never saved ------------------------------------------------

LOOKS_LIKE_THE_KEY = "That looks like the key itself; paste it in the other box."
PASTED_KEYS = ["sk-" + "pasted-key-0123456789", "abc def ghi", "Bearer " + "x" * 30, "hooks.example.com/a/b?k=1 2"]


@pytest.mark.parametrize("pasted", PASTED_KEYS)
def test_a_key_pasted_as_where_it_is_kept_is_refused_on_the_backup_key_route(tmp_path, pasted):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    refused = c.post(f"{api}/backup-key", json={"reference": pasted, "fingerprint": fingerprint_of(c, api)})
    assert refused.status_code == 400 and LOOKS_LIKE_THE_KEY in refused.text and pasted not in refused.text
    assert encrypt_setting(ws) == "" and everywhere_but_the_keys(ws, pasted) == []


@pytest.mark.parametrize("pasted", PASTED_KEYS)
def test_a_key_pasted_as_where_it_is_kept_is_refused_on_an_addons_secret(tmp_path, pasted):
    ws, cfg, store = addon_workspace(tmp_path)
    c, api = client(ws, cfg, store)
    refused = c.post(addon_url(api, "api-key"), json={"reference": pasted, "fingerprint": fingerprint_of(c, api)})
    assert refused.status_code == 400 and LOOKS_LIKE_THE_KEY in refused.text
    assert workspace_secrets(ws) == {} and everywhere_but_the_keys(ws, pasted) == []


@pytest.mark.parametrize("pasted", PASTED_KEYS)
def test_a_key_pasted_into_a_secret_setting_on_the_settings_screen_is_refused(tmp_path, pasted):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    refused = c.post(
        f"{api}/settings", json={"changes": {"storage.backups.encrypt": pasted}, "fingerprint": fingerprint_of(c, api)}
    )
    assert refused.status_code in (400, 422) and LOOKS_LIKE_THE_KEY in refused.text
    assert encrypt_setting(ws) == "" and everywhere_but_the_keys(ws, pasted) == []


def test_the_places_a_secret_can_be_kept_are_still_taken_on_the_settings_screen(tmp_path, named):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    for typed, held in (("BACKUP_KEY", "env:BACKUP_KEY"), ("env:BACKUP_KEY", "env:BACKUP_KEY")):
        done = c.post(
            f"{api}/settings",
            json={"changes": {"storage.backups.encrypt": typed}, "fingerprint": fingerprint_of(c, api)},
        )
        assert done.status_code == 200, done.text
        assert encrypt_setting(ws) == held
    from engine.secrets import NotAPlace, checked_reference

    assert checked_reference("file:/home/someone/keys/backup") == "file:/home/someone/keys/backup"
    for typed in ("file:abc123", "env:has space"):
        with pytest.raises(NotAPlace) as refused:
            checked_reference(typed)
        assert refused.value.unset is False


# ---- an AI account's "saved access key" field takes only a place (re-check 5, item 6, S-1696) ----------------------


def ai_settings_files(ws):
    """The text of the settings file the AI accounts are written to, empty when there is none."""
    path = ws.config_dir / "ai.yaml"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


@pytest.mark.parametrize("pasted", PASTED_KEYS)
@pytest.mark.usefixtures("services_out_of_reach")
def test_a_key_pasted_as_an_ai_accounts_saved_key_is_refused_on_every_route_and_never_written(tmp_path, pasted, named):
    from engine.setup import known_endpoints

    paid = next(e for e in known_endpoints() if e["base_url"] and not e["local"] and not e["program"])
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    models = {"everyday": "model-a"}
    made = {"name": "kept", "adapter": paid["adapter"], "endpoint": paid["id"], "key_ref": "env:SOME_KEY"}
    done = c.post(f"{api}/ai/accounts", json={**made, "models": models, "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    before = ai_settings_files(ws)
    key_ref = "env:" + pasted
    # The routes that save take the settings' fingerprint; the ones that only check a key don't.
    asked = [
        ("ai/accounts", {**made, "name": "other", "key_ref": key_ref, "models": models}, True),
        ("ai/accounts/kept", {"key_ref": key_ref}, True),
        ("ai/accounts/kept/billing", {"key_ref": key_ref}, True),
        ("ai/models", {"endpoint": paid["id"], "key_ref": key_ref}, False),
        ("ai/account-check", {"endpoint": paid["id"], "key_ref": key_ref, "models": models}, False),
        ("ai/accounts/kept/billing-keys", {"key_ref": key_ref}, False),
    ]
    for route, body, saves in asked:
        sent = {**body, "fingerprint": fingerprint_of(c, api)} if saves else body
        refused = c.post(f"{api}/{route}", json=sent)
        assert refused.status_code == 400 and LOOKS_LIKE_THE_KEY in refused.text, (route, refused.text)
        assert pasted not in refused.text, route
    assert ai_settings_files(ws) == before and everywhere_but_the_keys(ws, pasted) == []


@pytest.mark.usefixtures("services_out_of_reach")
def test_an_ai_accounts_saved_key_given_by_name_is_kept_as_the_place_it_names(tmp_path, named):
    from engine.setup import known_endpoints

    paid = next(e for e in known_endpoints() if e["base_url"] and not e["local"] and not e["program"])
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    body = {"name": "kept", "adapter": paid["adapter"], "endpoint": paid["id"], "models": {"everyday": "model-a"}}
    done = c.post(f"{api}/ai/accounts", json={**body, "key_ref": "SOME_KEY", "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    assert load_config(ws.config_dir, env={}).ai.providers["kept"].auth == "env:SOME_KEY"
    changed = c.post(
        f"{api}/ai/accounts/kept", json={"key_ref": "env:OTHER_KEY", "fingerprint": fingerprint_of(c, api)}
    )
    assert changed.status_code == 200, changed.text
    assert load_config(ws.config_dir, env={}).ai.providers["kept"].auth == "env:OTHER_KEY"


# ---- a key shaped like a variable's name is refused too: nothing is set under it (the fix check, gap 6, S-1806) ----

NO_SUCH_SECRET = "No secret of that name is set. If this is the key itself, paste it in the other box."


def word_shaped_keys():
    """Made-up keys in the shapes the fix check saved through the field: letters, digits and underscores only, so each
    reads as a variable's name. Each carries its own mark, so a search finds only that one."""
    hexes = "0123456789abcdef"
    return {
        "aiza": "AIza" + "Sy" + "Q7mark1" + "x" * 26,
        "underscored": "gsk" + "_" + "mark2" + "Q" * 47,
        "hex": "e3" + (hexes * 4)[:62],
        "letters-and-digits": "mark4" + "Zx9" * 9,
        "base64-plain": "bWFyazU" + "Kq2" * 11,
    }


def eight_routes(paid, models, key_ref):
    """The eight routes that take a saved key's place, each with the body that reaches the place's check. The last
    flag: whether the route saves (and so takes the settings' fingerprint)."""
    made = {"name": "other", "adapter": paid["adapter"], "endpoint": paid["id"], "models": models}
    return [
        ("ai/accounts", {**made, "key_ref": key_ref}, True),
        ("ai/accounts/kept", {"key_ref": key_ref}, True),
        ("ai/accounts/kept/switch-estimate", {"key_ref": key_ref}, True),
        ("ai/accounts/kept/switch-check", {"key_ref": key_ref}, True),
        ("ai/accounts/kept/billing", {"key_ref": key_ref}, True),
        ("ai/accounts/kept/billing-keys", {"key_ref": key_ref}, False),
        ("ai/models", {"endpoint": paid["id"], "key_ref": key_ref}, False),
        ("ai/account-check", {"endpoint": paid["id"], "key_ref": key_ref, "models": models}, False),
    ]


@pytest.mark.parametrize("shape", sorted(word_shaped_keys()))
@pytest.mark.usefixtures("services_out_of_reach")
def test_a_key_shaped_like_a_name_is_refused_on_all_eight_routes_and_found_in_no_file_answer_or_log(
    tmp_path, named, caplog, shape
):
    from engine.setup import known_endpoints

    caplog.set_level(logging.DEBUG)
    pasted = word_shaped_keys()[shape]
    paid = next(e for e in known_endpoints() if e["base_url"] and not e["local"] and not e["program"])
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    models = {"everyday": "model-a"}
    kept = {"name": "kept", "adapter": paid["adapter"], "endpoint": paid["id"], "key_ref": "env:SOME_KEY"}
    done = c.post(f"{api}/ai/accounts", json={**kept, "models": models, "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    before = ai_settings_files(ws)
    answers = []
    for key_ref in ("env:" + pasted, pasted):
        for route, body, saves in eight_routes(paid, models, key_ref):
            sent = {**body, "fingerprint": fingerprint_of(c, api)} if saves else body
            refused = c.post(f"{api}/{route}", json=sent)
            answers.append(refused.text)
            assert refused.status_code == 400 and NO_SUCH_SECRET in refused.text, (route, key_ref, refused.text)
    answers.append(c.get(f"{api}/settings").text)
    assert ai_settings_files(ws) == before
    assert everywhere_but_the_keys(ws, pasted) == []
    assert not [a for a in answers if pasted in a]
    assert pasted not in caplog.text


@pytest.mark.usefixtures("services_answer")
def test_a_variable_that_is_set_is_still_taken_by_name_and_shown_by_its_name(tmp_path, monkeypatch):
    from engine.setup import known_endpoints

    paid = next(e for e in known_endpoints() if e["base_url"] and not e["local"] and not e["program"])
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    body = {"name": "kept", "adapter": paid["adapter"], "endpoint": paid["id"], "models": {"everyday": "model-a"}}
    unset = c.post(f"{api}/ai/accounts", json={**body, "key_ref": "MY_AI_KEY", "fingerprint": fingerprint_of(c, api)})
    assert unset.status_code == 400 and NO_SUCH_SECRET in unset.text
    monkeypatch.setenv("MY_AI_KEY", "set-for-my-ai-key")
    done = c.post(f"{api}/ai/accounts", json={**body, "key_ref": "MY_AI_KEY", "fingerprint": fingerprint_of(c, api)})
    assert done.status_code == 200, done.text
    assert load_config(ws.config_dir, env={}).ai.providers["kept"].auth == "env:MY_AI_KEY"
    again = c.post(f"{api}/ai/accounts/kept", json={"key_ref": "env:MY_AI_KEY", "fingerprint": fingerprint_of(c, api)})
    assert again.status_code == 200, again.text
    # A file's place is taken by its path, and the key in it is what the service is asked with.
    kept = tmp_path / "model-key"
    kept.write_text("set-in-a-file", encoding="utf-8")
    path = c.post(f"{api}/ai/accounts/kept", json={"key_ref": f"file:{kept}", "fingerprint": fingerprint_of(c, api)})
    assert path.status_code == 200, path.text
    assert load_config(ws.config_dir, env={}).ai.providers["kept"].auth == f"file:{kept}"


@pytest.mark.parametrize("typed", ["sk-ab12cd34ef56gh78", "abcdefghijklmnop", "env:ABCDEFGH1234"])
@pytest.mark.usefixtures("mail_server_out_of_reach")
def test_a_password_pasted_as_the_place_a_sources_password_is_kept_is_refused_and_never_written(
    tmp_path, caplog, typed
):
    caplog.set_level(logging.DEBUG)
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    new = new_source(mailbox_kind(c, api))
    with_place = {**new, "settings": {**new["settings"], "password": typed}}
    added = c.post(f"{api}/watch/sources", json={**with_place, "fingerprint": fingerprint_of(c, api)})
    assert added.status_code == 400, added.text
    made = c.post(
        f"{api}/watch/sources",
        json={**new, "secrets": {"password": TYPED}, "fingerprint": fingerprint_of(c, api)},
    )
    assert made.status_code == 200, made.text
    kept = sources(ws)[-1]
    changed = c.post(
        f"{api}/watch/sources/{kept.id}",
        json={"settings": {**kept.settings, "password": typed}, "fingerprint": fingerprint_of(c, api)},
    )
    assert changed.status_code == 400, changed.text
    same = c.post(
        f"{api}/watch/sources/{kept.id}",
        json={"label": "Post", "settings": kept.settings, "fingerprint": fingerprint_of(c, api)},
    )
    assert same.status_code == 200, same.text  # the place it has already is not typed again
    word = typed.removeprefix("env:")
    assert everywhere_but_the_keys(ws, word) == []
    assert word not in added.text + changed.text + caplog.text
