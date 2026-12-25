"""One bad item never takes a whole list away (S-2413, design 7.5): an address that can't be read is no link, wherever a
saved one is read, and it isn't saved as one; and a list that meets a record it can't show leaves that one out, shows
the rest, and says so on the list and in the log, with a way to open or remove it."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.connectors.feed import parse
from engine.documents import inlines
from engine.origin import source_origin
from engine.pointed_parts import normalize_link
from engine.storage import Store, WriteContext
from engine.web_address import openable, readable
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records, without_first_go

TOKEN = "safe-lists-token"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.safe_lists")
#: Addresses that look like links and that a reader can't take apart: a stray bracket, a port that is no number.
SITE = "example.com"
BROKEN = [f"http://{rest}" for rest in ("[broken/story", f"{SITE}:port/story", "[::1", "")]
#: Every list a person works from, by its path.
LISTS = ["followups", "open-items", "today/todo", "today/queue", "brief?form=morning"]


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}, raise_server_exceptions=False) as client:
        yield client, app.state.store, cfg


def _make(store: Store, record: str, /, **fields) -> str:
    with store.transaction() as tx:
        return tx.create(record, fields, _TEST).id


def _source(store: Store, url: str | None) -> str:
    return _make(
        store,
        "source",
        received_at="2026-01-01T00:00:00+00:00",
        kind="watched:feed",
        title="Clinic opens at 9",
        content_hash="0" * 64,
        trust="untrusted",
        url=url,
    )


def _work_from(store: Store, cfg, source: str) -> dict[str, str]:
    """What the assistant makes of an entry: a to-do of the person's, one of someone else's, and a question to each."""
    me = cfg.workspace.user.person
    other = next(p["id"] for p in fixture_records(DEMO_B, "person") if p["id"] != me)
    return {
        "mine": _make(
            store, "action", text="Book the clinic", owners=[{"person": me}], source=source, due="2026-01-02"
        ),
        "theirs": _make(store, "action", text="Send the form", owners=[{"person": other}], source=source),
        "to_me": _make(store, "question", to=me, title="Which morning?", kind="question", source=source),
        "to_them": _make(store, "question", to=other, title="Is the form ready?", kind="question", source=source),
    }


# ---- an address that can't be read ----------------------------------------------------------------------------------


@pytest.mark.parametrize("address", BROKEN)
def test_an_address_that_cant_be_read_is_no_link_wherever_one_is_read(address):
    assert openable(address) is None and readable(address) is None

    class Source:
        id = "SRC-1"
        data = {"url": address}

    assert source_origin(Source()) == {"kind": "source", "source": "SRC-1"}
    assert normalize_link(address) == address
    assert all("url" not in run for run in inlines(f"[Clinic]({address})"))


def test_an_address_that_can_be_read_is_kept_as_it_is():
    page = f"https://{SITE}:8443/a?b=c#d"
    assert openable(f" {page} ") == page and readable(page) == page
    assert readable("mid:one@example.com") == "mid:one@example.com"  # not a page, and still what the service gave
    assert openable("mid:one@example.com") is None
    assert readable(None) is None and openable(7) is None


def test_a_page_that_names_its_feed_with_a_broken_address_is_refused_in_words():
    from engine.connectors import ConnectorError

    page = f'<!doctype html><head><link rel="alternate" type="application/rss+xml" href="{BROKEN[0]}"></head>'
    with pytest.raises(ConnectorError) as refused:
        parse(page.encode(), 5, f"https://{SITE}/news")
    assert "a web page, not a feed" in str(refused.value.detail)


@pytest.mark.parametrize("address", BROKEN[:2])
def test_a_to_do_from_an_entry_with_a_broken_link_leaves_every_list_open(api, address):
    client, store, cfg = api
    made = _work_from(store, cfg, _source(store, address))
    for path in LISTS:
        answer = client.get(f"/api/{path}")
        assert answer.status_code == 200, f"{path}: {answer.text}"
        left = client.get("/api/left-out", params={"list": path.split("?")[0]})
        assert left.json() == [], "nothing is left out: the item is shown, with its saved text to open"
    mine = next(a for a in client.get("/api/today/todo").json() if a["action"] == made["mine"])
    assert mine["origin"]["kind"] == "source"


# ---- a record that raises, whatever the cause ------------------------------------------------------------------------


@pytest.fixture
def broken(api, monkeypatch):
    """A record of each kind whose own words can't be read: any part that reads the fields of `bad` raises."""
    client, store, cfg = api
    made = _work_from(store, cfg, _source(store, None))
    bad: set[str] = set()
    from engine.storage import store as module

    parsed = module._stored

    class Unreadable(dict):
        def _refuse(self, *_a, **_k):
            raise KeyError("a field no reader expects")

        __getitem__ = get = __contains__ = _refuse

    def stored(row):
        found = parsed(row)
        if found.id in bad:
            return module.Stored(found.kind, found.id, found.version, found.deleted, Unreadable(found.data))
        return found

    monkeypatch.setattr(module, "_stored", stored)
    monkeypatch.setattr("engine.storage.frozen.FREEZE_SHARED", False)
    return client, store, cfg, made, bad


@pytest.mark.parametrize(
    ("path", "which"),
    [
        ("followups", "theirs"),
        ("followups", "to_them"),
        ("open-items", "mine"),
        ("open-items", "to_me"),
        ("today/todo", "mine"),
        ("today/queue", "to_me"),
        ("brief?form=morning", "mine"),
    ],
)
def test_a_list_leaves_out_the_one_record_it_cant_show_and_says_so(broken, caplog, path, which):
    client, store, _cfg, made, bad = broken
    whole = client.get(f"/api/{path}")
    assert whole.status_code == 200
    bad.add(made[which])
    with caplog.at_level(logging.WARNING, logger="engine.safe_lists"):
        answer = client.get(f"/api/{path}")
    assert answer.status_code == 200, answer.text
    assert made[which] not in answer.text
    others = [i for k, i in made.items() if k != which and i in whole.text]
    assert all(i in answer.text for i in others), "the rest is shown"
    [left] = client.get("/api/left-out", params={"list": path.split("?")[0]}).json()
    assert left["id"] == made[which] and left["kind"] in ("action", "question")
    said = [r.getMessage() for r in caplog.records]
    assert len(said) == 1 and made[which] in said[0]

    # The same read again finds it at once and logs nothing new.
    caplog.clear()
    assert client.get(f"/api/{path}").status_code == 200
    assert not caplog.records

    # Once it can be read again, it is back and the list has nothing left out.
    bad.clear()
    again = client.get(f"/api/{path}").text
    assert made[which] in again or made[which] not in whole.text  # the brief may count a to-do without naming it
    assert client.get("/api/left-out", params={"list": path.split("?")[0]}).json() == []


def test_two_bad_records_are_both_left_out_and_nothing_is_written(broken):
    client, store, _cfg, made, bad = broken
    before = store.read().ledger_position()
    bad.update({made["mine"], made["to_me"]})
    answer = client.get("/api/open-items")
    assert answer.status_code == 200
    assert {x["id"] for x in client.get("/api/left-out", params={"list": "open-items"}).json()} == bad
    bad.clear()
    assert store.read().ledger_position() == before
    assert store.read().get("action", made["mine"]) is not None, "it was left out of the read, never deleted"


def test_the_item_left_out_can_be_removed_and_brought_back(broken):
    client, store, _cfg, made, bad = broken
    bad.add(made["mine"])
    assert client.get("/api/open-items").status_code == 200
    bad.clear()  # what fails is the list, not the record: its own fields are fine
    done = client.post(f"/api/actions/{made['mine']}/drop", json={"reason": "It couldn't be shown"})
    assert done.status_code == 200, done.text
    assert client.get("/api/left-out", params={"list": "open-items"}).status_code == 200
    assert store.read().get("action", made["mine"]).data["status"] == "dropped"


def test_a_fault_no_record_explains_is_still_an_error(api, monkeypatch):
    client, _store, _cfg = api

    def fails(*_a, **_k):
        raise RuntimeError("nothing to do with any record")

    monkeypatch.setattr("api.open_items_routes.open_actions", fails)
    assert client.get("/api/open-items").status_code == 500


def test_a_list_nobody_knows_is_refused(api):
    client, _store, _cfg = api
    assert client.get("/api/left-out", params={"list": "nonsense"}).status_code == 422


def test_records_left_out_are_seen_as_deleted_only_inside_the_block(api):
    _client, store, cfg = api
    made = _work_from(store, cfg, _source(store, None))
    before = store.read().ledger_position()
    with store.read_scope():
        assert store.read().get("action", made["mine"]) is not None
        with store.leaving_out([("action", made["mine"])]):
            assert store.read().get("action", made["mine"]) is None
            assert made["mine"] not in {a.id for a in store.read().shared_list("action")}
        assert store.read().get("action", made["mine"]) is not None
        assert made["mine"] in {a.id for a in store.read().shared_list("action")}
    assert store.read().get("action", made["mine"]).version == 1
    assert store.read().ledger_position() == before


def test_a_write_inside_the_block_never_keeps_what_was_left_out(api):
    _client, store, cfg = api
    made = _work_from(store, cfg, _source(store, None))
    with store.leaving_out([("action", made["mine"])]):
        _make(store, "action", text="Another", owners=[{"person": cfg.workspace.user.person}])
    assert store.read().get("action", made["mine"]) is not None
