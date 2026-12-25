"""Add-ons from the screen with no command line: a catalog's address is added in place and read at once, and a read
token for a private release file is typed there and kept like any typed secret (the settings hold only where)."""

import hashlib
import stat

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import pack_install, packs
from engine.config import load_config
from tests.test_pack_install import RELEASE, WEB, wheel
from tests.test_setup import make

CATALOG = f"{WEB}catalog.example.com/packs.yaml"
OTHER = f"{WEB}other.example.com/packs.yaml"
TOKEN = "read-" + "token-value-1"


@pytest.fixture
def screen(tmp_path, monkeypatch):
    """The app with no catalog listed; whichever catalog is added lists one installable add-on."""
    data = wheel()
    entry = packs.Entry(
        id="packdemo", name="Pack demo", release={"url": RELEASE, "sha256": hashlib.sha256(data).hexdigest()}
    )
    bare = packs.Entry(id="bare", name="Bare", install="Ask the publisher.")
    monkeypatch.setattr(packs, "read_feeds", lambda urls, *a, **k: [packs.Feed(u, [entry, bare]) for u in urls])
    tokens: list = []

    def download(url, sha, token=None, client=None):
        tokens.append(token)
        if token != TOKEN:
            raise pack_install.NeedsToken("this add-on's download is private")
        return data

    monkeypatch.setattr(pack_install, "download", download)
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    ws, cfg, store = make(tmp_path)
    store.close()
    return ws, cfg, tokens


def start(ws, cfg):
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"
    return c, cfg.server.base_path.rstrip("/") + "/api"


def hosted(cfg):
    update = {"mode": "hosted", "public_url": f"{WEB}app.example.com"}
    return cfg.__class__(files={**cfg.files, "server": cfg.server.model_copy(update=update)}, sources={})


def feeds_of(ws):
    return list(load_config(ws.config_dir, env={}).workspace.plugins.catalog.feeds)


def fingerprint(c, api):
    return c.get(f"{api}/settings").json()["fingerprint"]


def test_a_catalog_added_from_the_screen_is_saved_and_listed_without_a_restart(screen):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    assert c.get(f"{api}/packs").json()["feeds"] == []
    added = c.post(f"{api}/packs/catalogs", json={"address": f" {CATALOG} ", "fingerprint": fingerprint(c, api)})
    assert added.status_code == 200, added.text
    assert added.json()["needs_restart"] is False
    assert feeds_of(ws) == [CATALOG]
    view = c.post(f"{api}/packs/refresh").json()
    assert [(f["address"], f["removable"]) for f in view["feeds"]] == [(CATALOG, True)]
    assert {p["id"]: p["release_host"] for p in view["available"]} == {"packdemo": "releases.example.com", "bare": None}
    assert {p["id"]: p["installable"] for p in view["available"]} == {"packdemo": True, "bare": False}


@pytest.mark.parametrize(
    "address",
    [
        "",
        "catalog.example.com/packs.yaml",
        "http" + "://catalog.example.com/packs.yaml",
        f"{WEB}",
        f"{WEB}a b.example.com/x",
    ],
)
def test_an_address_that_isnt_an_https_address_is_refused_in_plain_words(screen, address):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    refused = c.post(f"{api}/packs/catalogs", json={"address": address, "fingerprint": fingerprint(c, api)})
    assert refused.status_code == 400 and "starting with https://" in refused.json()["detail"]
    assert feeds_of(ws) == []


def test_a_catalog_listed_twice_is_refused_and_one_can_be_taken_off_again(screen):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    first = c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    again = c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": first.json()["fingerprint"]})
    assert again.status_code == 409 and "already" in again.json()["detail"]
    second = c.post(f"{api}/packs/catalogs", json={"address": OTHER, "fingerprint": first.json()["fingerprint"]})
    assert feeds_of(ws) == [CATALOG, OTHER]
    gone = c.post(
        f"{api}/packs/catalogs/remove", json={"address": CATALOG, "fingerprint": second.json()["fingerprint"]}
    )
    assert gone.status_code == 200 and feeds_of(ws) == [OTHER]
    missing = c.post(
        f"{api}/packs/catalogs/remove", json={"address": CATALOG, "fingerprint": gone.json()["fingerprint"]}
    )
    assert missing.status_code == 404


def test_a_read_token_typed_on_the_screen_is_kept_privately_and_the_install_then_uses_it(screen):
    ws, cfg, tokens = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    # Without a token the install says a token would fix it, in a header the screen reads.
    refused = c.post(f"{api}/packs/packdemo/install")
    assert refused.status_code == 409 and refused.headers["X-Cockpit-Needs"] == "read-token"
    assert tokens == [None]
    kept = c.post(f"{api}/packs/packdemo/token", json={"token": f" {TOKEN} ", "fingerprint": fingerprint(c, api)})
    assert kept.status_code == 200, kept.text
    assert TOKEN not in kept.text and kept.json()["needs_restart"] is False
    file = ws.private_dir / "keys" / "release-token-releases-example-com"
    assert file.read_text(encoding="utf-8").strip() == TOKEN
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    held = load_config(ws.config_dir, env={}).workspace.plugins.catalog.release_tokens
    assert held == {"releases.example.com": f"file:{file.resolve()}"}
    assert TOKEN not in (ws.config_dir / "workspace.yaml").read_text(encoding="utf-8")
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200, done.text
    assert tokens[-1] == TOKEN


def test_a_read_token_can_be_given_as_where_it_is_kept_instead(screen, monkeypatch):
    monkeypatch.setenv("RELEASE_TOKEN", TOKEN)
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    given = c.post(
        f"{api}/packs/packdemo/token", json={"reference": "RELEASE_TOKEN", "fingerprint": fingerprint(c, api)}
    )
    assert given.status_code == 200, given.text
    held = load_config(ws.config_dir, env={}).workspace.plugins.catalog.release_tokens
    assert held == {"releases.example.com": "env:RELEASE_TOKEN"}
    assert not (ws.private_dir / "keys").exists()
    # A token whose variable isn't set any more says a token is needed.
    monkeypatch.delenv("RELEASE_TOKEN")
    missing = c.post(f"{api}/packs/packdemo/install")
    assert missing.status_code == 409 and missing.headers["X-Cockpit-Needs"] == "read-token"


def test_a_hosted_app_refuses_a_typed_token_but_takes_where_it_is_kept(screen, monkeypatch):
    monkeypatch.setenv("RELEASE_TOKEN", TOKEN)
    ws, cfg, _ = screen
    c, api = start(ws, hosted(cfg))
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    refused = c.post(f"{api}/packs/packdemo/token", json={"token": TOKEN, "fingerprint": fingerprint(c, api)})
    assert refused.status_code == 400 and "can't be pasted" in refused.json()["detail"]
    assert TOKEN not in refused.text and not (ws.private_dir / "keys").exists()
    assert load_config(ws.config_dir, env={}).workspace.plugins.catalog.release_tokens == {}
    given = c.post(
        f"{api}/packs/packdemo/token", json={"reference": "env:RELEASE_TOKEN", "fingerprint": fingerprint(c, api)}
    )
    assert given.status_code == 200


@pytest.mark.parametrize("body", [{}, {"token": " "}, {"token": TOKEN, "reference": "env:X"}])
def test_a_token_needs_exactly_one_of_a_typed_value_or_a_place(screen, body):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    refused = c.post(f"{api}/packs/packdemo/token", json={**body, "fingerprint": fingerprint(c, api)})
    assert refused.status_code == 400 and "one of the two" in refused.json()["detail"]
    assert not (ws.private_dir / "keys").exists()


def test_a_token_for_an_add_on_with_no_release_or_no_catalog_entry_is_refused(screen):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    no_release = c.post(f"{api}/packs/bare/token", json={"token": TOKEN, "fingerprint": fingerprint(c, api)})
    assert no_release.status_code == 409
    unknown = c.post(f"{api}/packs/nothing/token", json={"token": TOKEN, "fingerprint": fingerprint(c, api)})
    assert unknown.status_code == 404
    assert not (ws.private_dir / "keys").exists()


def test_a_refused_save_takes_back_a_token_it_kept(screen):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    stale = c.post(f"{api}/packs/packdemo/token", json={"token": TOKEN, "fingerprint": "stale"})
    assert stale.status_code == 409
    assert not (ws.private_dir / "keys" / "release-token-releases-example-com").exists()


def test_saving_a_read_token_can_be_undone_through_the_settings(screen):
    ws, cfg, _ = screen
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    kept = c.post(f"{api}/packs/packdemo/token", json={"token": TOKEN, "fingerprint": fingerprint(c, api)})
    change = kept.json()["changes"][0]
    assert change["key"] == "workspace.plugins.catalog.release_tokens"
    undone = c.post(
        f"{api}/settings",
        json={"changes": {change["key"]: change["before"]}, "reset": [], "fingerprint": kept.json()["fingerprint"]},
    )
    assert undone.status_code == 200, undone.text
    assert load_config(ws.config_dir, env={}).workspace.plugins.catalog.release_tokens == {}


@pytest.fixture
def moved(tmp_path, monkeypatch):
    """A catalog kept from before: its entry names a release address that no longer answers, while the catalog read
    again names the new one. Counts each re-read and each download."""
    data = wheel()
    sha = hashlib.sha256(data).hexdigest()
    old = RELEASE
    new = RELEASE.replace("pack-0.1.0", "pack-0.1.1")
    seen = {"refreshed": 0, "downloads": [], "fresh_works": True}

    def entry(url):
        return packs.Entry(id="packdemo", name="Pack demo", release={"url": url, "sha256": sha})

    def read_feeds(urls, *a, refresh=False, **k):
        seen["refreshed"] += 1 if refresh else 0
        return [packs.Feed(u, [entry(new if refresh else old)]) for u in urls]

    def download(url, expected, token=None, client=None):
        seen["downloads"].append(url)
        if url == old or not seen["fresh_works"]:
            raise pack_install.NeedsToken(
                "this add-on's download is private, so it needs an access key, or its address is wrong"
            )
        return data

    monkeypatch.setattr(packs, "read_feeds", read_feeds)
    monkeypatch.setattr(pack_install, "download", download)
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    ws, cfg, store = make(tmp_path)
    store.close()
    c, api = start(ws, cfg)
    c.post(f"{api}/packs/catalogs", json={"address": CATALOG, "fingerprint": fingerprint(c, api)})
    seen["refreshed"] = 0
    return c, api, seen, old, new


def test_a_release_that_moved_since_the_catalog_was_kept_is_found_by_reading_the_catalog_once_more(moved):
    c, api, seen, old, new = moved
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200, done.text
    assert seen["downloads"] == [old, new]  # the kept entry failed, the fresh one was tried once
    assert seen["refreshed"] == 1


def test_when_the_fresh_release_fails_too_it_says_so_in_plain_words_after_one_re_read_only(moved):
    c, api, seen, old, new = moved
    seen["fresh_works"] = False
    refused = c.post(f"{api}/packs/packdemo/install")
    assert refused.status_code == 409 and refused.headers["X-Cockpit-Needs"] == "read-token"
    assert "access key" in refused.json()["detail"] and "release file" not in refused.json()["detail"]
    assert seen["downloads"] == [old, new] and seen["refreshed"] == 1  # never a loop


def test_a_release_that_did_not_change_is_not_tried_again(moved, monkeypatch):
    c, api, seen, old, new = moved
    monkeypatch.setattr(
        packs,
        "read_feeds",
        lambda urls, *a, refresh=False, **k: [
            packs.Feed(u, [packs.Entry(id="packdemo", name="Pack demo", release={"url": old, "sha256": "0" * 64})])
            for u in urls
        ],
    )
    refused = c.post(f"{api}/packs/packdemo/install")
    assert refused.status_code == 409 and refused.headers["X-Cockpit-Needs"] == "read-token"
    assert seen["downloads"] == [old]


def test_an_open_release_installs_from_the_apps_own_catalog_with_no_catalog_or_token_step(screen, monkeypatch):
    """A tester adds no catalog and keeps no token: the app's own catalog lists the add-on and its open release
    downloads as it is. The step asking for a token appears only when a host refuses the download (the test above)."""
    ws, cfg, tokens = screen
    data = wheel()
    monkeypatch.setattr(
        pack_install, "download", lambda url, sha, token=None, client=None: tokens.append(token) or data
    )
    import api.pack_routes as routes

    monkeypatch.setattr(routes, "product", lambda: {"pack_catalog": CATALOG})
    c, api = start(ws, cfg)
    # No catalog was added by hand and no token is kept; the app's own catalog is the one listed.
    assert feeds_of(ws) == []
    assert load_config(ws.config_dir, env={}).workspace.plugins.catalog.release_tokens == {}
    view = c.post(f"{api}/packs/refresh").json()
    assert [f["removable"] for f in view["feeds"]] == [False]
    assert {p["id"]: p["installable"] for p in view["available"]}["packdemo"] is True
    done = c.post(f"{api}/packs/packdemo/install")
    assert done.status_code == 200, done.text
    assert tokens == [None]
