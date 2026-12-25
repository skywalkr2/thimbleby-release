"""What is shown before something is sent to the assistant (design 6.25, "Before submit"): the side, what goes, the
account that would answer, where its data goes, the price state and the ask-first amount. It is worked out from the
router's own choice and the pricing and data-path rules, never by calling an account, and never creates a request. The
accounts are the stand-in, set up as each case needs; names and ids come from the fixtures."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from engine import sides
from engine.ai.adapters.stub import set_responder
from engine.ai.catalog import Catalogs
from engine.config.schema import Price
from engine.storage import Store, WriteContext
from engine.submit_disclosure import disclose
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B, fixture_records

ACTION = next(a for a in fixture_records(DEMO_B, "action") if a.get("status", "open") == "open")
HOST = "http://192.168.1.9/v1"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    use = cfg.ai.tiers["routine"].use
    provider, _, model = use.partition("/")
    asked: list[str] = []
    set_responder(lambda task: asked.append(task.kind) or json.dumps({"summary": "x", "ops": []}))
    yield cfg, store, Catalogs(tmp_path / "catalog.json", 24), provider, f"{provider}/{model}", asked
    store.close()
    set_responder(None)


def test_the_disclosure_names_the_account_its_data_path_and_the_price_state_for_a_kind_of_work(env):
    cfg, store, catalogs, provider, key, asked = env
    before = len(store.read().list("request"))
    # Priced per use, at an address on another computer.
    cfg.ai.providers[provider].flat_rate = False
    cfg.ai.providers[provider].base_url = HOST
    cfg.ai.prices[key] = Price(input_per_million=1.0, output_per_million=2.0)
    paid = disclose(store, cfg, catalogs, "ask")
    assert (paid.account, paid.data_path, paid.price_state) == (provider, "remote", "priced")
    assert paid.confirm_above_usd == cfg.ai.budgets.confirm_above_usd and not paid.go_needed
    # A flat plan, on this computer.
    cfg.ai.prices.pop(key)
    cfg.ai.providers[provider].flat_rate = True
    cfg.ai.providers[provider].base_url = "http://localhost:11434/v1"
    flat = disclose(store, cfg, catalogs, "hand_in")
    assert (flat.account, flat.data_path, flat.price_state) == (provider, "local", "flat")
    # A conversation says the record it sends, how many older items may join it, and the record's own side.
    talk = disclose(store, cfg, catalogs, "conversation", record=("action", ACTION["id"]))
    assert talk.record == ("action", ACTION["id"]) and talk.history_results == cfg.steward.conversation.history_results
    # Working it out asked nobody and made no request.
    assert asked == [] and len(store.read().list("request")) == before


def test_an_unknown_price_and_an_unknown_data_path_are_said_as_unknown(env):
    cfg, store, catalogs, provider, key, _ = env
    cfg.ai.prices.pop(key, None)
    cfg.ai.providers[provider].flat_rate = False
    cfg.ai.providers[provider].base_url = None
    cfg.ai.providers[provider].kind = None
    found = disclose(store, cfg, catalogs, "ask")
    assert (found.account, found.data_path, found.price_state) == (provider, "unknown", "unknown")
    assert found.go_needed, "an unknown price always waits for the person's go"


def test_with_no_account_for_the_work_none_is_named_and_never_the_first_one(env):
    cfg, store, catalogs, provider, _, _ = env
    cfg.ai.tiers["routine"].use = "missing/default"
    cfg.ai.tiers["routine"].fallback = []
    found = disclose(store, cfg, catalogs, "ask")
    assert (found.account, found.data_path, found.price_state) == (None, None, None)


def test_a_side_is_named_and_an_ask_on_no_side_says_it_spans_every_side(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        names = sides.side_names(store.read(), cfg)
        side, name = next(iter(names.items()))
        catalogs = Catalogs(tmp_path / "catalog.json", 24)
        on = disclose(store, cfg, catalogs, "ask", side=side)
        assert (on.side, on.side_name, on.spans_every_side) == (side, name, False)
        every = disclose(store, cfg, catalogs, "ask")
        assert (every.side, every.spans_every_side) == (None, True)
    finally:
        store.close()


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    yield TestClient(application, headers={"Authorization": "Bearer t"}), application.state.store
    set_responder(None)


def test_the_disclosure_route_calls_nobody_and_creates_no_request(app):
    client, store = app
    asked: list[str] = []
    set_responder(lambda task: asked.append(task.kind) or "{}")
    before = len(store.read().list("request"))
    got = client.get(
        "/api/disclosure", params={"kind": "conversation", "record_kind": "action", "record_id": ACTION["id"]}
    )
    assert got.status_code == 200
    body = got.json()
    assert body["record"] == {"kind": "action", "id": ACTION["id"]} and body["account"]
    assert body["confirm_above_usd"] >= 0 and body["price_state"] in ("priced", "flat", "unknown")
    assert client.get("/api/disclosure", params={"kind": "ask"}).status_code == 200
    assert client.get("/api/disclosure", params={"kind": "hand_in"}).status_code == 200
    assert asked == [] and len(store.read().list("request")) == before


def test_the_disclosure_route_refuses_what_it_cannot_describe(app):
    client, _ = app
    assert client.get("/api/disclosure", params={"kind": "elsewhere"}).status_code == 400
    assert client.get("/api/disclosure", params={"kind": "conversation"}).status_code == 404
    gone = {"kind": "conversation", "record_kind": "action", "record_id": "ACT-none"}
    assert client.get("/api/disclosure", params=gone).status_code == 404


def test_restricted_material_names_only_an_account_allowed_to_see_it(env):
    """What the person marks restricted is never shown as going to an account that isn't allowed to see it: the
    disclosure names the account the router would really use at that level, or none."""
    cfg, store, catalogs, provider, _, _ = env
    cfg.ai.providers[provider].allowed_data = ["open", "internal"]
    assert disclose(store, cfg, catalogs, "ask").account == provider
    held = disclose(store, cfg, catalogs, "hand_in", sensitivity="restricted")
    assert (held.account, held.data_path, held.price_state) == (None, None, None)
    cfg.ai.providers[provider].allowed_data = ["open", "internal", "restricted"]
    assert disclose(store, cfg, catalogs, "hand_in", sensitivity="restricted").account == provider


def test_an_account_kept_from_the_material_is_named_as_kept_from_it_never_as_no_account(env):
    """S-1136: with an account set up that may not see the work's level, the disclosure says which account and which
    level, so the hand-in form never says no account is set up; with none set up at all it names nobody."""
    cfg, store, catalogs, provider, _, _ = env
    cfg.ai.providers[provider].allowed_data = ["open", "internal"]
    held = disclose(store, cfg, catalogs, "hand_in", sensitivity="restricted")
    assert held.account is None and held.level == "restricted" and held.blocked == (provider,)
    assert disclose(store, cfg, catalogs, "ask").level == "internal"
    cfg.ai.tiers["routine"].use = "missing/default"
    cfg.ai.tiers["routine"].fallback = []
    none = disclose(store, cfg, catalogs, "hand_in", sensitivity="restricted")
    assert none.account is None and none.blocked == ()


def test_the_disclosure_counts_the_saved_parts_the_typed_words_point_at_by_the_reading_rule(tmp_path):
    """The count is worked out by the rule that reads the parts when the work runs: a link to something saved on a side
    the work may read counts, one saved on another side doesn't, and calling it asks nobody."""
    import hashlib

    from api.app import create_app
    from engine.storage import WriteContext

    ws = init_workspace(tmp_path / "two", template=DEMO_A, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    site = "https://" + "example.com"

    def save(path: str, project: str) -> None:
        text = f"Fictional page words {path}."
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        with store.transaction() as tx:
            tx.create(
                "source",
                {
                    "received_at": "2026-10-01T09:00:00+00:00",
                    "kind": "pasted",
                    "title": path,
                    "content_hash": digest,
                    "trust": "untrusted",
                    "projects": [project],
                    "sensitivity": "internal",
                    "url": f"{site}/{path}",
                },
                WriteContext("watcher", "untrusted", "test.saved"),
            )

    save("mine", here)
    save("theirs", there)
    set_responder(lambda task: pytest.fail("nobody was to be called"))
    before = len(store.read().list("request"))
    with TestClient(application, headers={"Authorization": "Bearer t"}) as client:

        def count(words: str, side: str | None) -> int:
            params = {"kind": "ask", "words": words, **({"side": side} if side else {})}
            return client.get("/api/disclosure", params=params).json()["parts"]

        both = f"Compare {site}/mine with {site}/theirs please"
        assert count("What is on this side?", here) == 0
        assert count(both, here) == 1, "only the one on the side the work may read"
        assert count(both, there) == 1
        assert count(both, None) == 2
        assert len(store.read().list("request")) == before
    set_responder(None)


def test_a_hand_in_on_the_only_side_is_private_because_it_is_on_that_side_and_the_form_says_so(tmp_path):
    """S-1196: with Personal as the only side, a usual hand-in lands on Personal and carries its level, so the form says
    private and why (the same level the stopped line gives), not the confidential a plain note would be; a level the
    person chose is named as chosen."""
    ws = init_workspace(tmp_path / "ws", git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        catalogs = Catalogs(tmp_path / "catalog.json", 24)
        only = sides.only_side(store.read(), cfg)
        assert only is not None and cfg.workspace.project.personal_data_level == "restricted"
        found = disclose(store, cfg, catalogs, "hand_in")
        assert (found.level, found.level_because, found.level_side_name) == (
            "restricted",
            "side",
            sides.side_name_of(store.read(), cfg, only),
        )
        chosen = disclose(store, cfg, catalogs, "hand_in", sensitivity="restricted")
        assert (chosen.level, chosen.level_because) == ("restricted", "chosen")
    finally:
        store.close()


def test_a_question_on_a_person_or_a_business_names_the_sides_it_reads(tmp_path):
    """What the line under the message says is read is what the packet reads: the sides the person is on, never every
    side for someone who is on one."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        catalogs = Catalogs(tmp_path / "catalog.json", 24)
        (one, first), (two, second) = list(sides.side_names(store.read(), cfg).items())[:2]
        context = WriteContext(actor="pm", trust="trusted", op="test")
        with store.transaction() as tx:
            on = {
                name: tx.create("person", {"full_name": f"Pat {name}", "sides": held}, context).id
                for name, held in {"One": [one], "Both": [one, two], "Nowhere": []}.items()
            }
            shop = tx.create("organization", {"name": "Shop", "side": two}, context).id
            loose = tx.create("action", {"text": "Loose", "owners": [{"person": on["One"]}]}, context).id

        def said(kind: str, record: str):
            found = disclose(store, cfg, catalogs, "conversation", record=(kind, record))
            return found.side, found.side_name, found.spans_every_side

        assert said("person", on["One"]) == (one, first, False)
        assert said("person", on["Both"]) == (None, f"{first}, {second}", False)
        assert said("person", on["Nowhere"]) == (None, None, True)
        assert said("organization", shop) == (two, second, False)
        assert said("action", loose) == (None, sides.word(cfg, "disclosure.off_every_side"), False)
    finally:
        store.close()
