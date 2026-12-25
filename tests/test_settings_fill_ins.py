"""Texts the settings hold that the app fills in, or uses as a pattern (design 4.0): one that can't be is refused when
it is saved, and one a file already holds gives way to the default, so no page fails. Each test starts from a workspace
made by `init_workspace`."""

from __future__ import annotations

import string

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import cleaning, greetings, settings, sides, stages
from engine.config import FILES, load_config
from engine.config.schema import MESSAGE_BLANKS, STAGE_WORDING, MessageSettings
from engine.config.yaml_edit import set_key
from engine.names import People
from engine.storage import Store, WriteContext
from engine.worker import is_live
from engine.workspace import init_workspace

GREETING, CLOSING = "language.messages.greeting", "language.messages.closing"


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "ws", git=False)


def hold(ws, key: str, value) -> None:
    """The value in the workspace's file, as a version with no check kept it."""
    name, *path = key.split(".")
    file = ws.config_dir / f"{name}.yaml"
    file.write_text(set_key(file.read_text(encoding="utf-8"), path, value), encoding="utf-8")


def save(ws, changes, allow=()):
    store = Store(ws.db_path)
    try:
        cfg = load_config(ws.config_dir, env={})
        seen = settings.fingerprint(ws.config_dir)
        return settings.save(ws, cfg, store, changes=changes, reset=[], read_fingerprint=seen, env={}, allow=allow)
    finally:
        store.close()


@pytest.mark.parametrize(
    "bad", ["Hi {name},", "Hi {first_name", "Hi {},", "Hi {first_name.x},", "Hi {first_name:9999}"]
)
def test_a_greeting_that_cant_be_filled_in_is_refused_in_plain_words(ws, bad):
    before = (ws.config_dir / "language.yaml").read_text(encoding="utf-8")
    with pytest.raises(settings.SettingsRefused) as refused:
        save(ws, {GREETING: bad})
    assert refused.value.reason == "A greeting can only use {first_name}."
    assert (ws.config_dir / "language.yaml").read_text(encoding="utf-8") == before


def test_a_closing_is_sent_as_written_so_a_blank_in_it_is_refused(ws):
    with pytest.raises(settings.SettingsRefused) as refused:
        save(ws, {CLOSING: "Thanks, {first_name}"})
    assert refused.value.reason == "A closing is sent as it is written, so it can't use { or }."
    save(ws, {CLOSING: "Best,", GREETING: "Dear {first_name},"})
    words = load_config(ws.config_dir, env={}).language.messages
    assert (words.greeting, words.closing) == ("Dear {first_name},", "Best,")


def test_the_refusal_is_shown_beside_its_own_line(ws):
    cfg = load_config(ws.config_dir, env={})
    with TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"}) as client:
        seen = client.get("/api/settings").json()["fingerprint"]
        body = {"changes": {GREETING: "Hi {name},"}, "reset": [], "fingerprint": seen}
        answer = client.post("/api/settings", json=body)
    assert answer.status_code == 400 and "A greeting can only use {first_name}." in answer.text


def test_a_stored_greeting_and_closing_that_cant_be_used_give_way_to_the_defaults_and_no_page_fails(ws):
    hold(ws, GREETING, "Hi {name},")
    hold(ws, CLOSING, "Thanks {")
    cfg = load_config(ws.config_dir, env={})
    shipped = MessageSettings()
    assert (cfg.language.messages.greeting, cfg.language.messages.closing) == (shipped.greeting, shipped.closing)
    assert set(cfg.unusable) == {GREETING, CLOSING}
    with TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"}) as client:
        for page in ("settings", "followups", "today/queue"):
            assert client.get(f"/api/{page}").status_code == 200, page
    store = Store(ws.db_path, cfg=cfg)
    try:
        with store.transaction() as tx:
            who = tx.create("person", {"full_name": "Ottoline Marlowe"}, WriteContext("pm", "trusted", "test")).id
        assert greetings.opening(cfg, People(store, cfg), who) == "Hi Ottoline,"
    finally:
        store.close()


def test_a_stored_text_that_cant_be_used_doesnt_stop_another_setting_from_being_saved(ws):
    hold(ws, GREETING, "Hi {name},")
    save(ws, {CLOSING: "Best,"})
    assert load_config(ws.config_dir, env={}).language.messages.closing == "Best,"
    save(ws, {GREETING: "Dear {first_name},"})
    cfg = load_config(ws.config_dir, env={})
    assert cfg.unusable == {} and cfg.language.messages.greeting == "Dear {first_name},"


def test_the_greeting_and_the_closing_apply_without_a_restart():
    assert is_live(GREETING) and is_live(CLOSING)


def test_every_line_the_app_fills_in_is_checked_and_its_shipped_words_pass():
    shipped = MessageSettings()
    filled = {}
    for name in MessageSettings.model_fields:
        blanks = {blank for _, blank, _, _ in string.Formatter().parse(getattr(shipped, name)) if blank}
        if blanks:
            filled[name] = blanks
    assert {name: set(blanks) for name, blanks in MESSAGE_BLANKS.items()} == {
        k: v for k, v in filled.items() if k != "greeting"
    } | {"mentioned_name": {"where", "name"}}  # its shipped words leave out where the name is


@pytest.mark.parametrize("name", sorted(MESSAGE_BLANKS))
def test_a_line_that_cant_be_filled_in_gives_way_to_the_shipped_one(ws, name):
    hold(ws, f"language.messages.{name}", "It went {wrong}")
    cfg = load_config(ws.config_dir, env={})
    assert getattr(cfg.language.messages, name) == getattr(MessageSettings(), name)
    with pytest.raises(settings.SettingsRefused) as refused:
        save(ws, {f"language.messages.{name}": "It went {wrong}"}, allow=("language.messages.",))
    assert refused.value.reason.startswith("This line can only use {")


def test_the_rules_words_and_the_patterns_are_checked_and_give_way_too(ws):
    rule = {"name": "Newsletters", "kind": "bulk-mail", "why": "Set aside: {because}"}
    held = {
        "watch.triage": [rule],
        "dispatch.cleaning.remove_patterns": ["(unclosed"],
        "language.reported_speech.chat_line_patterns": ["[unclosed"],
    }
    for key, value in held.items():
        with pytest.raises(settings.SettingsRefused):
            save(ws, {key: value}, allow=tuple(held))
        hold(ws, key, value)
    cfg = load_config(ws.config_dir, env={})
    assert cfg.watch.triage[0].name == "Newsletters" and cfg.watch.triage[0].why == ""
    assert cfg.dispatch.cleaning == FILES["dispatch"]().cleaning
    assert cfg.language.reported_speech.chat_line_patterns is None
    assert cleaning.clean("A note", cfg.dispatch.cleaning).text == "A note"


def test_your_own_words_for_a_line_the_engine_fills_in_give_way_to_the_shipped_ones(ws):
    key = "greeting.personal"
    hold(ws, "ui.wording", {key: "Hey {nickname}!"})
    hold(ws, "stages.wording.stage_unknown", "No {step} here.")
    cfg = load_config(ws.config_dir, env={})
    shipped = sides.word(None, key).format(first_name="Ottoline")
    assert sides.word(cfg, key).format(first_name="Ottoline") == shipped
    assert yaml.safe_load(yaml.safe_dump(cfg.ui.model_dump()["wording"])) == {key: "Hey {nickname}!"}
    told = stages.wording(cfg, "stage_unknown").format(stage="sorting")
    assert told == STAGE_WORDING["stage_unknown"].format(stage="sorting")
    hold(ws, "ui.wording", {key: "Hey {first_name}!"})
    assert sides.word(load_config(ws.config_dir, env={}), key).format(first_name="Ottoline") == "Hey Ottoline!"
