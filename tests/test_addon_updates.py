"""A newer version of an installed add-on is one quiet line on Today, taken or put off there, and the Add-ons screen
says the same of it."""

import hashlib
import importlib
import json
import time

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import pack_install, packs
from tests.test_pack_install import RELEASE, WEB, duo_wheel
from tests.test_setup import make

CATALOG = f"{WEB}catalog.example.com/packs.yaml"


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """The app with version 0.1.0 of a made-up file of two add-ons installed and one of them on, and a catalog the
    person marked as their own: `offer` keeps a copy of it that lists a version."""
    from engine import shipped

    monkeypatch.setattr(shipped, "product", lambda: {})
    monkeypatch.setattr("api.pack_routes.product", lambda: {})
    place = tmp_path / "site"
    place.mkdir()
    monkeypatch.setattr(pack_install, "target", lambda: place)
    monkeypatch.syspath_prepend(str(place))
    pack_install.install(duo_wheel(), place)
    importlib.invalidate_caches()
    ws, cfg, store = make(tmp_path)
    store.close()
    path = ws.config_dir / "workspace.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["plugins"] = {
        **data.get("plugins", {}),
        "enabled": ["alpha"],
        "catalog": {"feeds": [CATALOG], "own_feeds": [CATALOG]},
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setattr(pack_install, "download", lambda url, sha, token=None, client=None: files[sha])
    files = {}

    def offer(version, **extra):
        data = duo_wheel(version)
        sha = hashlib.sha256(data).hexdigest()
        files[sha] = data
        entries = [
            {"id": n, "name": f"Name of {n}", "version": version, "release": {"url": RELEASE, "sha256": sha}, **extra}
            for n in ("alpha", "beta")
        ]
        text = json.dumps({"version": 1, "packs": entries})
        kept = {CATALOG: {"text": text, "read_at": time.time(), "sig": None}}
        (ws.private_dir / packs.CACHE_FILE).write_text(json.dumps(kept), encoding="utf-8")

    app = create_app(ws, cfg, "t", start_worker=False)
    c = TestClient(app)
    c.headers["Authorization"] = "Bearer t"
    return c, cfg.server.base_path.rstrip("/") + "/api", offer


def lines(c, api):
    found = [x for x in c.get(f"{api}/today/queue").json() if x["kind"] == "addon_update"]
    return [(x["subject"], x["names"], x["text"], x["version"]) for x in found]


BOTH = ["Name of alpha", "Name of beta"]


def test_a_newer_version_is_one_line_for_the_file_and_goes_once_it_is_installed(shop):
    c, api, offer = shop
    offer("0.1.0")
    assert lines(c, api) == []
    offer("0.2.0")
    assert lines(c, api) == [("alpha", BOTH, "0.1.0", "0.2.0")]
    row = next(p for p in c.get(f"{api}/packs").json()["available"] if p["id"] == "alpha")
    assert (row["installed_version"], row["version"], row["update_ready"]) == ("0.1.0", "0.2.0", True)

    assert c.post(f"{api}/packs/alpha/install").status_code == 200
    assert lines(c, api) == []
    row = next(p for p in c.get(f"{api}/packs").json()["available"] if p["id"] == "alpha")
    assert row["update_ready"] is False, "it is on this computer, so it isn't offered a second time"


def test_not_now_hides_that_version_until_a_newer_one_and_undo_brings_it_back(shop):
    c, api, offer = shop
    offer("0.2.0")
    assert c.post(f"{api}/packs/alpha/update/later").status_code == 200
    assert lines(c, api) == []
    assert c.post(f"{api}/packs/alpha/update/later/undo").status_code == 200
    assert [line[3] for line in lines(c, api)] == ["0.2.0"]
    c.post(f"{api}/packs/alpha/update/later")
    offer("0.3.0")
    assert [line[3] for line in lines(c, api)] == ["0.3.0"]


def test_an_older_listing_or_one_for_another_version_of_the_app_is_no_update(shop):
    c, api, offer = shop
    offer("0.0.9")
    assert lines(c, api) == []
    assert not any(p["update_ready"] for p in c.get(f"{api}/packs").json()["available"])
    offer("0.2.0", plugin_api=">=90")
    assert lines(c, api) == []
    assert not any(p["update_ready"] for p in c.get(f"{api}/packs").json()["available"])
    assert c.post(f"{api}/packs/alpha/update/later").status_code == 404


def test_an_update_of_an_addon_that_is_off_waits_on_the_addons_screen(shop, tmp_path):
    c, api, offer = shop
    offer("0.2.0")
    path = tmp_path / "ws" / "config" / "workspace.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["plugins"]["enabled"] = []
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert lines(c, api) == []
    assert all(p["update_ready"] for p in c.get(f"{api}/packs").json()["available"])
