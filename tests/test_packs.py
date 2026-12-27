"""Finding packs (design 3.11): catalog feeds read on request and kept for offline use, what a pack adds, reaches and
keeps written from its manifest, its AI jobs priced on the workspace's own accounts, and the Add-ons routes."""

from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import engine.net
from engine import packs
from engine.config import load_config
from tests.conftest import DEMO_B
from tests.test_sign_in import signing as signing  # noqa: F401 - the fixture

FIXTURES = Path(__file__).parent / "fixtures" / "network"
N = yaml.safe_load((FIXTURES / "network.yaml").read_text(encoding="utf-8"))
FEED_TEXT = (FIXTURES / "packs.yaml").read_text(encoding="utf-8")
FEED = f"https://{N['catalog_host']}/packs.yaml"
#: A feed the person marked as their own, so it needs no signature; a signature file is never found.
OWN = packs.Trust((), own=True)


def feed_only(text, calls=None):
    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        return httpx.Response(404) if str(request.url).endswith(".sig") else httpx.Response(200, text=text)

    return httpx.MockTransport(handler)


def test_a_feed_keeps_good_entries_and_notes_the_rest():
    feed = packs.parse(FEED, FEED_TEXT)
    assert [e.id for e in feed.entries] == ["harbor"]
    assert any("entry 2" in n for n in feed.notes) and any("listed twice" in n for n in feed.notes)
    assert any("entry 4" in n for n in feed.notes)  # an http homepage is refused
    assert packs.parse(FEED, "just words").error and packs.parse(FEED, "version: 2\npacks: []").error


def test_the_summary_comes_from_the_manifest_not_the_description():
    entry = packs.parse(FEED, FEED_TEXT).entries[0]
    what = packs.summary(entry.provides, entry.requires)
    assert what["adds"]["item_types"] == ["shipment", "berth"] and what["adds"]["screens"] == 1
    assert what["adds"]["ai_work"] == 2 and what["adds"]["today"] == 1
    # No label can be read for an add-on that isn't running, so the entry is empty rather than the id in words.
    assert what["reaches"] == {
        "sign_ins": [""],
        "hosts": ["port.example.com"],
        "programs": ["manifest-checker"],
        "keys": 1,
    }
    assert what["keeps"] == "restricted"
    assert packs.compatible(entry, "0.3.33") is True and packs.compatible(entry, "0.4.0") is False


def test_keys_from_the_person_leave_out_those_its_sign_ins_bring_with_them_s1804():
    """A careful person reading what an add-on can access: the app registration a sign-in brings with it (a running
    add-on says so; one the app's maintainers make comes with it) is not a key they give, and any other declared key
    is."""
    from types import SimpleNamespace

    listed = packs.parse(FEED, FEED_TEXT).entries[0]
    assert listed.provides.get("sign_ins") and listed.requires.get("secrets")
    entry = listed.model_copy(update={"maintainers": False})
    assert packs.summary(entry.provides, entry.requires, None, packs.entry_supplied(entry, {}))["reaches"]["keys"] == 1
    ours = listed.model_copy(update={"maintainers": True})
    assert packs.summary(ours.provides, ours.requires, None, packs.entry_supplied(ours, {}))["reaches"]["keys"] == 0
    secrets = list(entry.requires["secrets"])
    own = SimpleNamespace(plugin=entry.id, default_client_id="id", client_id=secrets[0], client_secret=None)
    bare = SimpleNamespace(plugin=entry.id, default_client_id=None, client_id=secrets[0], client_secret=None)
    running = packs.supplied_secrets([own], lambda _s: True)
    assert packs.entry_supplied(entry, running) == {secrets[0]}
    # Running, with no registration of its own (or one that doesn't allow this app's address): the person gives it, even
    # for the maintainers' add-on.
    for given in (packs.supplied_secrets([bare], lambda _s: True), packs.supplied_secrets([own], lambda _s: False)):
        assert (
            packs.summary(ours.provides, ours.requires, None, packs.entry_supplied(ours, given))["reaches"]["keys"] == 1
        )


def test_the_summary_says_what_an_entry_will_ask_for_in_each_group_and_nothing_for_an_empty_one():
    what = packs.summary(
        {"channels": ["p/send", "p/write"], "sign_ins": ["p/account"], "connectors": []},
        {"reads": ["coverage", "reading", "bogus"], "secrets": ["k"], "network": ["a.example.com"]},
    )
    assert what["core_reads"] == ["coverage", "reading"] and what["acts"] == 2
    assert what["reaches"]["hosts"] == ["a.example.com"] and what["reaches"]["keys"] == 1
    assert packs.summary({}, {"reads": ["reading"]})["core_reads"] == ["reading"]
    none = packs.summary({}, {})
    assert none["core_reads"] == [] and none["acts"] is None and none["reads"] == []
    assert none["reaches"] == {"sign_ins": [], "hosts": [], "programs": [], "keys": 0}
    assert none["keeps"] == "internal"


def test_a_sign_in_is_named_by_the_label_its_add_on_declares_never_by_its_id():
    provides = {"sign_ins": ["print/account", "print/other"]}
    named = packs.summary(provides, {}, {"print/account": "your Print account"})["reaches"]["sign_ins"]
    assert named == ["your Print account", ""]
    assert "account" not in " ".join(packs.summary(provides, {})["reaches"]["sign_ins"])


def test_feeds_are_kept_and_read_again_only_when_old_or_asked(tmp_path, monkeypatch):
    calls = []

    def serve(request):
        if str(request.url).endswith(".sig"):
            return httpx.Response(404)
        calls.append(str(request.url))
        return httpx.Response(200, text=FEED_TEXT) if len(calls) < 3 else httpx.Response(503)

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(serve))
    first = packs.read_feeds([FEED], tmp_path, 24, now=1000.0, trust=lambda _u: OWN)
    assert first[0].entries and len(calls) == 1
    packs.read_feeds([FEED], tmp_path, 24, now=2000.0, trust=lambda _u: OWN)
    assert len(calls) == 1  # fresh enough: the kept copy
    packs.read_feeds([FEED], tmp_path, 24, now=2000.0 + 25 * 3600, trust=lambda _u: OWN)
    assert len(calls) == 2
    offline = packs.read_feeds([FEED], tmp_path, 24, refresh=True, now=3000.0 + 50 * 3600, trust=lambda _u: OWN)
    assert offline[0].entries and "kept earlier" in offline[0].notes[0]
    # What went wrong is said in words, never as a failure code or the address.
    assert "the site isn't answering" in offline[0].notes[0] and "outage" not in offline[0].notes[0]


def test_a_catalog_that_cannot_be_read_says_why_in_words_with_no_code_and_no_address(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(404)))
    (feed,) = packs.read_feeds([FEED], tmp_path, 24, now=1000.0, trust=lambda _u: OWN)
    assert feed.error == "Nothing is at that address"
    assert "404" not in feed.error and "not_found" not in feed.error and FEED not in feed.error


def test_ai_jobs_are_priced_on_the_workspaces_accounts(tmp_path):
    from engine.ai.router import Router
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        job = packs.parse(FEED, FEED_TEXT).entries[0].ai_jobs[0]
        router = Router(cfg, store, env={})
        unpriced = packs.job_cost(cfg, router, job)
        assert unpriced["usd"] is None and unpriced["tokens"] == 10_000 and unpriced["account"]
        use = cfg.ai.tiers["routine"].use
        priced_cfg = load_config(
            ws.config_dir,
            env={},
            flags={f"ai.prices.{use}": {"input_per_million": 1.0, "output_per_million": 4.0}},
        )
        priced = packs.job_cost(priced_cfg, Router(priced_cfg, store, env={}), job)
        assert priced["usd"] == pytest.approx((6000 * 1.0 + 4000 * 4.0) / 1e6)
    finally:
        store.close()


def test_the_add_ons_routes_list_available_and_installed(tmp_path, monkeypatch):
    from api.app import create_app
    from engine.workspace import init_workspace

    monkeypatch.setattr(engine.net, "TRANSPORT", feed_only(FEED_TEXT))
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["feeds"] = [FEED]
    settings["plugins"]["catalog"]["own_feeds"] = [FEED]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"
    api = cfg.server.base_path.rstrip("/") + "/api"
    body = c.get(f"{api}/packs").json()
    pack = body["available"][0]
    assert pack["id"] == "harbor" and pack["compatible"] is True and pack["installed_version"] is None
    assert pack["homepage_domain"] == N["catalog_host"] and pack["feed"] == N["catalog_host"]
    assert pack["what"]["keeps"] == "restricted" and [j["label"] for j in pack["costs"]][0] == "Summarizing a shipment"
    assert body["feeds"][0]["notes"]
    installed = {p["name"]: p for p in body["installed"]}
    assert installed["example"]["enabled"] is ("example" in cfg.workspace.plugins.enabled)  # off in core-only runs
    assert installed["example"]["what"]["adds"]["item_types"] == ["reminder"]
    assert c.post(f"{api}/packs/refresh").status_code == 200
    settings["plugins"]["catalog"]["enabled"] = False
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    off = TestClient(create_app(ws, load_config(ws.config_dir, env={}), "t", start_worker=False))
    off.headers["Authorization"] = "Bearer t"
    assert off.get(f"{api}/packs").json()["available"] == []


def test_the_app_s_own_catalog_is_marked_and_the_ones_the_person_added_are_not(tmp_path, monkeypatch):
    from api.app import create_app
    from engine.workspace import init_workspace

    shipped = "https" + "://catalog.example.com/packs.yaml"
    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, text=FEED_TEXT)))
    monkeypatch.setattr("api.pack_routes.product", lambda: {"pack_catalog": shipped})
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["feeds"] = [FEED]
    settings["plugins"]["catalog"]["shipped_feed"] = True
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"
    feeds = c.get(cfg.server.base_path.rstrip("/") + "/api/packs").json()["feeds"]
    by_address = {f["address"]: f for f in feeds}
    assert by_address[shipped]["own"] is True and by_address[shipped]["removable"] is False
    assert by_address[FEED]["own"] is False and by_address[FEED]["removable"] is True


def test_a_saved_former_shipped_catalog_is_read_at_the_current_address(tmp_path, monkeypatch):
    from api.app import create_app
    from engine.workspace import init_workspace

    former = f"https://{N['catalog_host']}/former/packs.yaml"
    current = f"https://{N['catalog_host']}/current/packs.yaml"
    requests = []

    def serve(request):
        if str(request.url).endswith(".sig"):
            return httpx.Response(404)
        requests.append(str(request.url))
        return httpx.Response(200, text=FEED_TEXT)

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(serve))
    monkeypatch.setattr(
        "api.pack_routes.product",
        lambda: {"pack_catalog": current, "pack_catalog_former": [former]},
    )
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["feeds"] = [former, FEED]
    settings["plugins"]["catalog"]["shipped_feed"] = True
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"

    c.headers["Authorization"] = "Bearer t"
    response = c.get(cfg.server.base_path.rstrip("/") + "/api/packs")
    assert response.status_code == 200, response.text
    feeds = response.json()["feeds"]
    by_address = {feed["address"]: feed for feed in feeds}

    assert set(requests) == {current, FEED}
    assert set(by_address) == {current, FEED}
    assert by_address[current]["own"] is True and by_address[current]["removable"] is False
    assert by_address[FEED]["own"] is False and by_address[FEED]["removable"] is True
    saved = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    assert saved["plugins"]["catalog"]["feeds"] == [former, FEED]


def test_a_saved_former_shipped_catalog_is_still_read_when_the_shipped_feed_is_off(tmp_path, monkeypatch):
    from api.app import create_app
    from engine.workspace import init_workspace

    former = f"https://{N['catalog_host']}/former/packs.yaml"
    current = f"https://{N['catalog_host']}/current/packs.yaml"
    requests = []

    def serve(request):
        if str(request.url).endswith(".sig"):
            return httpx.Response(404)
        requests.append(str(request.url))
        return httpx.Response(200, text=FEED_TEXT)

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(serve))
    monkeypatch.setattr(
        "api.pack_routes.product",
        lambda: {"pack_catalog": current, "pack_catalog_former": [former]},
    )
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["feeds"] = [former, FEED]
    settings["plugins"]["catalog"]["shipped_feed"] = False
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    c = TestClient(create_app(ws, cfg, "t", start_worker=False))
    c.headers["Authorization"] = "Bearer t"

    response = c.get(cfg.server.base_path.rstrip("/") + "/api/packs")
    assert response.status_code == 200, response.text
    # The person added the catalog themselves: it is still read, at its current address, and stays theirs to remove.
    assert set(requests) == {current, FEED}
    assert {feed["address"] for feed in response.json()["feeds"]} == {current, FEED}


def test_an_add_on_that_signs_in_says_whether_it_is_signed_in(signing):
    from tests.test_sign_in_sources import _app, _with_sources, sign_in

    ws, cfg, store, _ = signing
    store.close()
    _with_sources(ws)
    c, api = _app(ws, cfg)
    mine = lambda: next(p for p in c.get(f"{api}/packs").json()["installed"] if p["name"] == "p18")  # noqa: E731
    assert mine()["enabled"] and mine()["signed_in"] is False
    sign_in(c, api)
    assert mine()["signed_in"] is True
    # The row says what it signs in to by the label the add-on gave the sign-in, not by the sign-in's id.
    assert mine()["what"]["reaches"]["sign_ins"] == ["The service"]


def _worker_with_catalog(tmp_path, monkeypatch, transport):
    from api.app import create_app
    from engine.workspace import init_workspace

    monkeypatch.setattr(engine.net, "TRANSPORT", transport)
    monkeypatch.setattr("engine.worker.shipped_product", lambda *a, **k: {})
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["feeds"] = [FEED]
    settings["plugins"]["catalog"]["own_feeds"] = [FEED]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    app = create_app(ws, cfg, "t", start_worker=False)
    return ws, cfg, app.state.worker


def test_a_start_reads_the_catalogs_in_the_background_so_a_newer_entry_is_listed_without_refresh(tmp_path, monkeypatch):
    older = FEED_TEXT.replace("id: harbor", "id: dockside", 1)
    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, feed_only(FEED_TEXT))
    # The kept copy is recent (inside refresh_hours) but older than what the catalog lists now.
    import json
    import time

    (ws.private_dir / packs.CACHE_FILE).write_text(
        json.dumps({FEED: {"text": older, "read_at": time.time(), "sig": None}}), encoding="utf-8"
    )
    before = worker.events.version
    thread = worker.read_catalogs_soon()
    assert thread is not None
    thread.join(timeout=30)
    ids = [e.id for f in packs.read_feeds([FEED], ws.private_dir, 24, trust=lambda _u: OWN) for e in f.entries]
    assert ids == ["harbor"], "the screen's ordinary read, with no Refresh, lists the entry the catalog has now"
    assert worker.events.touched_since(before) == {"packs", "today"}, "the open screens are told to read again"


def test_a_start_offline_keeps_the_copy_and_says_why(tmp_path, monkeypatch):
    import json
    import time

    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, httpx.MockTransport(lambda r: httpx.Response(503)))
    (ws.private_dir / packs.CACHE_FILE).write_text(
        json.dumps({FEED: {"text": FEED_TEXT, "read_at": time.time(), "sig": None}}), encoding="utf-8"
    )
    thread = worker.read_catalogs_soon()
    thread.join(timeout=30)
    (feed,) = packs.read_feeds([FEED], ws.private_dir, 24, trust=lambda _u: OWN)  # an ordinary read, copy still fresh
    assert [e.id for e in feed.entries] == ["harbor"]
    assert "the site isn't answering" in feed.notes[0] and "kept earlier" in feed.notes[0]
    assert "outage" not in feed.notes[0]


def test_a_start_before_the_network_is_up_asks_again_by_itself_until_the_add_ons_are_listed(tmp_path, monkeypatch):
    """Opened a moment before the network answers, setup showed no mail add-on, and nothing asked again."""
    asked = []

    def answer(request):
        asked.append(str(request.url))
        if len(asked) < 3:
            raise httpx.ConnectError("refused")
        return feed_only(FEED_TEXT).handler(request)

    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, httpx.MockTransport(answer))
    waited = []
    monkeypatch.setattr(worker._stop, "wait", lambda seconds=None: bool(waited.append(seconds)))
    before = worker.events.version
    worker.read_catalogs_soon().join(timeout=30)
    assert waited == list(packs.UNREACHED_FIRST_WAITS[:2]), "soon at first, and not again once it answered"
    (feed,) = packs.read_feeds([FEED], ws.private_dir, 24, trust=lambda _u: OWN)
    assert [e.id for e in feed.entries] == ["harbor"]
    assert worker.events.touched_since(before) == {"packs", "today"}, "the open screens are told to read again"


def test_an_app_left_running_reads_the_catalogs_again_once_a_day(tmp_path, monkeypatch):
    """A newer version published while the app runs is found without a restart or the Add-ons screen being opened."""
    from datetime import timedelta

    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, feed_only(FEED_TEXT))
    worker.read_catalogs_soon().join(timeout=30)
    start = worker.now()
    hours = cfg.workspace.plugins.catalog.refresh_hours
    monkeypatch.setattr(worker, "now", lambda: start + timedelta(hours=hours - 1))
    assert worker.read_catalogs_if_due() is None
    monkeypatch.setattr(worker, "now", lambda: start + timedelta(hours=hours, minutes=1))
    thread = worker.read_catalogs_if_due()
    assert thread is not None
    thread.join(timeout=30)
    assert worker.read_catalogs_if_due() is None, "asked for once, not at every pass"


def test_asking_again_for_the_catalogs_ends_when_the_app_stops(tmp_path, monkeypatch):
    def refuse(_request):
        raise httpx.ConnectError("refused")

    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, httpx.MockTransport(refuse))
    thread = worker.read_catalogs_soon()
    worker.stop()
    thread.join(timeout=30)
    assert not thread.is_alive()


def test_a_start_with_no_catalog_listed_reads_nothing(tmp_path, monkeypatch):
    ws, cfg, worker = _worker_with_catalog(tmp_path, monkeypatch, httpx.MockTransport(lambda r: httpx.Response(500)))
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["catalog"]["enabled"] = False
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert worker.read_catalogs_soon() is None


def test_a_catalog_that_cant_be_reached_is_not_asked_again_by_every_screen(tmp_path):
    """Behind a network that doesn't answer, each screen that shows add-ons asked again and waited it out."""
    from engine.connectors import ConnectorError

    asked = []

    class Silent:
        def get(self, url, **_kw):
            asked.append(url)
            raise ConnectorError("offline", "no answer")

    def read(now, **kw):
        return packs.read_feeds([FEED], tmp_path, 24, web_for=lambda _u: Silent(), now=now, trust=lambda _u: OWN, **kw)

    first = read(1000.0)
    again = read(1010.0)
    assert asked == [FEED]
    assert first[0].error and again[0].error == first[0].error  # the reason is still said
    read(1011.0, refresh=True)
    assert len(asked) == 2  # Refresh asks at once
    read(1011.0 + packs.UNREACHED_RETRY_SECONDS)
    assert len(asked) == 3  # and so does the next look a minute later
