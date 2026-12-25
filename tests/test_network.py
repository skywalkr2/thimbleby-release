"""The core's web client, the feed connector, and plugins reaching only their declared hosts with their declared
secrets."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml

from engine.config import load_config
from engine.connectors import ConnectorContext, ConnectorError
from engine.connectors.feed import FeedSettings, parse, read_feed
from engine.net import WebClient
from tests.platforms import private_mode
from tests.test_watch import make

NOW = datetime(2030, 3, 4, 9, 0, tzinfo=UTC)

FIXTURES = Path(__file__).parent / "fixtures" / "network"
RSS = (FIXTURES / "rss.xml").read_bytes()
ATOM = (FIXTURES / "atom.xml").read_bytes()
N = yaml.safe_load((FIXTURES / "network.yaml").read_text(encoding="utf-8"))
NEWS, API, OTHER, ELSEWHERE, EVIL = (
    N[k] for k in ("news_host", "api_host", "other_host", "elsewhere_host", "evil_host")
)


def answering(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url}"
        if key not in routes:
            return httpx.Response(404)
        status, body, headers = routes[key]
        return httpx.Response(status, content=body, headers=headers or {})

    return httpx.MockTransport(handler)


def test_the_web_client_reaches_only_allowed_hosts_over_https():
    client = WebClient([NEWS], transport=answering({f"GET https://{NEWS}/feed": (200, b"ok", None)}))
    assert client.get(f"https://{NEWS}/feed").text == "ok"
    with pytest.raises(ConnectorError) as other:
        client.get(f"https://{ELSEWHERE}/feed")
    assert other.value.kind == "no_access"
    with pytest.raises(ConnectorError) as plain:
        client.get(f"http://{NEWS}/feed")
    assert plain.value.kind == "no_access"


def test_a_token_request_redirected_to_another_allowed_host_never_carries_its_body_or_headers_there():
    # A 307 or 308 would resend the sign-in code, refresh token or key; only the host it was meant for gets it.
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.host, request.content, request.headers.get("authorization")))
        if request.url.host == API and request.url.path == "/token":
            return httpx.Response(307, headers={"location": f"https://{OTHER}/token"})
        if request.url.host == API and request.url.path == "/moved":
            return httpx.Response(308, headers={"location": "/token-here"})
        return httpx.Response(200, content=b"ok")

    client = WebClient([API, OTHER], transport=httpx.MockTransport(handler))
    with pytest.raises(ConnectorError) as refused:
        client.post(
            f"https://{API}/token", data={"refresh_token": "kept-secret"}, headers={"Authorization": "Bearer k"}
        )
    assert refused.value.kind == "no_access"
    assert [host for _, host, _, _ in seen] == [API]  # the other host was never asked
    seen.clear()
    # the same host keeps the method and the body, as a 308 says
    assert client.post(f"https://{API}/moved", data={"a": "1"}).text == "ok"
    assert [(m, h, body) for m, h, body, _ in seen] == [("POST", API, b"a=1"), ("POST", API, b"a=1")]


WEB = "https" + "://"
SITE, WWW = N["site_host"], N["site_www"]


def sent_on(to, status=301, *, typed=SITE, path="/feed", follow=True, **sent):
    """Read a typed address whose service answers with a redirect: the answer (or the error) and what was asked."""
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(status, headers={"location": to, "set-cookie": f"signed-in=1; Domain={SITE}; Path=/"})
        return httpx.Response(200, content=b"the feed")

    client = WebClient([typed], same_site=follow, transport=httpx.MockTransport(handler))
    try:
        return client.get(f"{WEB}{typed}{path}", **sent), seen
    except ConnectorError as err:
        return err, seen
    finally:
        client.close()


@pytest.mark.parametrize("status", [301, 302, 303])
def test_a_typed_address_that_moves_within_its_own_site_is_read_there(status):
    """The address typed without its `www.` sends everyone on to the one with it, followed as a browser does."""
    got, seen = sent_on(f"{WEB}{WWW}/feed", status)
    assert got.text == "the feed" and [r.url.host for r in seen] == [SITE, WWW]
    back, _ = sent_on(f"{WEB}{SITE}/feed", status, typed=WWW)
    assert back.text == "the feed"
    country, _ = sent_on(f"{WEB}{N['site_country_www']}/feed", status, typed=N["site_country_host"])
    assert country.text == "the feed"


def test_a_sign_in_or_a_key_is_never_sent_on_to_the_new_host():
    got, seen = sent_on(f"{WEB}{WWW}/feed", headers={"Authorization": "Bearer key", "X-Api-Key": "key"})
    assert got.text == "the feed" and seen[0].headers["authorization"] == "Bearer key"
    assert not {"authorization", "x-api-key", "cookie"} & set(seen[1].headers)
    typed_in = f"me:kept@{SITE}"  # a sign-in written into the address itself
    client = WebClient([SITE], same_site=True, transport=httpx.MockTransport(lambda r: seen.append(r) or _moved(r)))
    seen.clear()
    assert client.get(f"{WEB}{typed_in}/feed").text == "the feed"
    assert "authorization" in seen[0].headers and "authorization" not in seen[1].headers


def _moved(request):
    there = request.url.host == WWW
    return (
        httpx.Response(200, content=b"the feed") if there else httpx.Response(301, headers={"location": f"{WEB}{WWW}/"})
    )


@pytest.mark.parametrize(
    ("typed", "to", "status"),
    [
        (SITE, f"{WEB}{N['site_moved_host']}/feed", 301),  # another site
        (N["site_country_host"], f"{WEB}{N['site_country_other']}/feed", 301),  # only the country's ending is shared
        (SITE, f"{WEB}{WWW}/feed", 307),  # asks for the same request again, elsewhere
        (SITE, f"{WEB}{WWW}/feed", 308),
    ],
)
def test_a_typed_address_that_moves_elsewhere_is_refused_naming_the_new_one(typed, to, status):
    err, seen = sent_on(to, status, typed=typed, path="/private/abc123")
    host = httpx.URL(to).host
    assert err.kind == "no_access" and len(seen) == 1
    assert host in err.detail and "abc123" not in err.detail and err.advice_key == "sources.advice.address_moved"


@pytest.mark.parametrize(
    ("typed", "to"),
    [
        (SITE, WEB + "127.0.0.1/feed"),
        (SITE, WEB + "localhost/feed"),
        (SITE, WEB + "printer/feed"),
        (SITE, "http" + f"://{WWW}/feed"),  # no longer protected on its way
        (SITE, f"{WEB}{WWW}:8443/feed"),
        ("10.0.0.7", WEB + "192.168.0.7/feed"),  # addresses in numbers have no site
        (N["site_inside"], f"{WEB}{N['site_inside_other']}/feed"),
    ],
)
def test_a_typed_address_is_never_followed_to_this_computer_or_a_private_network(typed, to):
    err, seen = sent_on(to, typed=typed)
    assert err.kind == "no_access" and len(seen) == 1


def test_a_client_that_wasnt_given_a_typed_address_follows_nothing_new():
    """An add-on reaches the hosts it declared, and no other host of the same site."""
    err, seen = sent_on(f"{WEB}{WWW}/feed", follow=False)
    assert err.kind == "no_access" and len(seen) == 1 and err.advice_key is None


def test_failures_become_connector_error_kinds():
    routes = {
        f"GET https://{API}/a": (401, b"", None),
        f"GET https://{API}/b": (503, b"", None),
        f"GET https://{API}/c": (400, b"pending", None),
        f"GET https://{API}/r": (302, b"", {"location": f"https://{EVIL}/x"}),
    }
    client = WebClient([API], transport=answering(routes))
    kinds = []
    for path in ("a", "b", "missing", "r"):
        with pytest.raises(ConnectorError) as err:
            client.get(f"https://{API}/{path}")
        kinds.append(err.value.kind)
    assert kinds == ["auth", "outage", "not_found", "no_access"]
    assert client.get(f"https://{API}/c").status == 400  # the caller decides what a 400 means

    def offline(request):
        raise httpx.ConnectError("no route to host")

    with pytest.raises(ConnectorError) as gone:
        WebClient([API], transport=httpx.MockTransport(offline)).get(f"https://{API}/a")
    assert gone.value.kind == "offline"


def test_a_feed_is_read_as_items_with_plain_text(tmp_path):
    items = parse(RSS, 10)
    assert [i.key for i in items] == ["n-1", "n-2"]
    assert (
        items[0].text == "The evening ferry leaves at six." and items[0].link == f"https://{NEWS}{N['first_link_path']}"
    )
    atom = parse(ATOM, 10)[0]
    assert (atom.key, atom.title, atom.author, atom.text) == (
        N["atom_key"],
        "Map revised",
        N["atom_author"],
        "New legend.",
    )
    client = WebClient([NEWS], transport=answering({f"GET https://{NEWS}/rss": (200, RSS, None)}))
    poll = read_feed(FeedSettings(url=f"https://{NEWS}/rss"), {}, ConnectorContext(tmp_path, web=client))
    assert len(poll.items) == 2 and poll.complete is False


def test_a_feed_that_declares_entities_is_refused():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel></channel></rss>'
    with pytest.raises(ConnectorError) as err:
        parse(bomb, 10)
    assert err.value.kind == "no_access"


PLUGIN = """
from pydantic import BaseModel
from engine.plugin_api import ConnectorError, Poll, Settings, SourceItem

class Config(Settings):
    pass

class BoardSettings(BaseModel):
    board: str
    api_host: str
    other_host: str
    elsewhere: bool = False

def poll(settings, state, context):
    token = context.secret("token")
    if token is None:
        raise ConnectorError("auth", "no token yet")
    host = "https://" + (settings.other_host if settings.elsewhere else settings.api_host)
    cards = context.web.get(host + "/boards/" + settings.board, headers={"Authorization": "Bearer " + token}).json()
    context.keep_secret("token", token + "-refreshed")
    return Poll([SourceItem(c["id"], c["title"], c["text"]) for c in cards], {})

def register(registrar):
    registrar.connector("p20/board", label="A board", settings=BoardSettings, poll=poll)
"""


def plugin_workspace(tmp_path, monkeypatch, *, elsewhere=False, secrets=None):
    import engine.net
    from engine.storage import Store

    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        if request.url.host != API:
            return httpx.Response(500)
        return httpx.Response(200, json=[{"id": "c1", "title": "Card", "text": "Ship the map"}])

    monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(handler))
    source = {
        "id": "b",
        "connector": "p20/board",
        "first_run": "all",
        "settings": {"board": "x", "elsewhere": elsewhere, "api_host": API, "other_host": OTHER},
    }
    ws, cfg, store = make(tmp_path, [source])
    store.close()
    folder = ws.root / "plugins" / "p20"
    folder.mkdir(parents=True)
    (folder / "fixture.py").write_text(PLUGIN, encoding="utf-8")
    manifest = {
        "name": "p20",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Network connector fixture",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {"connectors": ["p20/board"]},
        "requires": {"network": [API], "secrets": ["token"]},
    }
    (folder / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p20"]
    if secrets is not None:
        settings["plugins"]["secrets"] = {"p20": secrets}
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    assert store.plugins.active("p20"), store.plugins.status["p20"].reason
    return ws, cfg, store, seen


def test_a_plugin_connector_reaches_its_host_with_its_secret(tmp_path, monkeypatch):
    from engine.watch import refresh

    token_file = tmp_path / "token.txt"
    token_file.write_text("abc", encoding="utf-8")
    ws, cfg, store, seen = plugin_workspace(tmp_path, monkeypatch, secrets={"token": f"file:{token_file}"})
    try:
        result = refresh(ws, store, cfg, "b", NOW)
        assert len(result.new) == 1 and seen["auth"] == "Bearer abc"
        kept = ws.private_dir / "keys" / "p20" / "token"
        assert kept.read_text(encoding="utf-8").strip() == "abc-refreshed" and private_mode(kept)
    finally:
        store.close()


def test_without_a_secret_the_source_asks_to_sign_in(tmp_path, monkeypatch):
    from engine.watch import refresh

    ws, cfg, store, _ = plugin_workspace(tmp_path, monkeypatch)
    try:
        result = refresh(ws, store, cfg, "b", NOW)
        assert result.outcome == "failed" and "Sign in" in result.problem
    finally:
        store.close()


def test_a_plugin_never_reaches_a_host_it_didnt_declare(tmp_path, monkeypatch):
    from engine.watch import refresh

    ws, cfg, store, _ = plugin_workspace(tmp_path, monkeypatch, elsewhere=True, secrets={"token": "env:P20_TOKEN"})
    monkeypatch.setenv("P20_TOKEN", "abc")
    try:
        result = refresh(ws, store, cfg, "b", NOW)
        # The refusal's own words are kept with the run, behind "Show details"; the sentence read is the app's.
        assert result.outcome == "failed" and "isn't a host" not in result.problem
        from engine.watch import last_run

        assert "isn't a host" in last_run(store, "b").data["error"]
    finally:
        store.close()


def test_a_connection_that_times_out_is_offline_never_an_outage_of_the_add_on():
    """S-0722: no connection could be made in time is the network being away; a slow answer is still an outage."""

    def no_connection_in_time(request):
        raise httpx.ConnectTimeout("no connection", request=request)

    def slow_answer(request):
        raise httpx.ReadTimeout("slow", request=request)

    for handler, kind in ((no_connection_in_time, "offline"), (slow_answer, "outage")):
        with pytest.raises(ConnectorError) as err:
            WebClient([API], transport=httpx.MockTransport(handler)).get(f"https://{API}/a")
        assert err.value.kind == kind
