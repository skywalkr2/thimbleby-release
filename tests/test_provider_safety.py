"""The AI setup never fails silently: no default account, a check of every tier, settings changed under a running
process, and no repeating an answer the PM sent back."""

import json
from datetime import UTC, datetime

import pytest
import yaml

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.ai.smoke import record, smoke_test, untested_since_change
from engine.ai.task import AiError
from engine.config import ConfigError
from engine.config.yaml_edit import set_key
from engine.dispatcher import process, send_back
from engine.intake import hand_in
from engine.storage import Store, WriteContext
from engine.worker import RESTART_NEEDED, Events, Worker
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, add_example_account, connection_answer

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    store = Store(ws.db_path)
    yield ws, store
    store.close()
    set_responder(None)


def test_a_fresh_workspace_has_no_ai_account_and_says_so(tmp_path):
    ws = init_workspace(tmp_path / "fresh", git=False)
    cfg = ws.config(env={})
    assert cfg.ai.providers == {} and cfg.ai.tiers["routine"].use == ""
    store = Store(ws.db_path)
    with store.transaction() as tx:
        cfg.workspace.user.person = tx.create(
            "person", {"full_name": "Someone"}, WriteContext("pm", "trusted", "test")
        ).id
    req = hand_in(ws, store, note="file this", now=NOW).request
    assert process(ws, store, cfg, Router(cfg, store, env={}), req, now=NOW) is None
    waiting = store.read().get("request", req).data["waiting"]
    # It says there is no account and names the kind of work in plain words, with no internal word on screen.
    assert "no AI account" in waiting and "everyday work" in waiting
    assert "routine" not in waiting and "tier" not in waiting
    store.close()


def test_a_tier_naming_a_missing_account_is_a_config_error(env):
    ws, _ = env
    with pytest.raises(ConfigError, match="no account 'nobody'"):
        ws.config(env={}, flags={"ai.tiers.routine.use": "nobody/model"})
    with pytest.raises(ConfigError, match="isn't a tier"):
        ws.config(env={}, flags={"ai.tasks.notes.tier": "missing"})


def test_the_smoke_test_tries_every_tier_with_each_tasks_parameters(env):
    ws, _ = env
    cfg = ws.config(env={})
    seen = []

    def responder(task):
        seen.append((task.temperature, task.max_output))
        return connection_answer(task)

    set_responder(responder)
    results = smoke_test(cfg, env={})
    assert {r.tier for r in results} == set(cfg.ai.tiers)
    notes = cfg.ai.tasks["notes"]
    assert (notes.temperature, notes.max_output) in seen
    assert all(r.ok for r in results)


def test_the_smoke_test_reports_a_refused_parameter_and_a_missing_key(env, tmp_path):
    ws, _ = env
    real, model, named = add_example_account(ws.config_dir / "ai.yaml")
    cfg = ws.config(env={}, flags={"ai.tiers.deep.use": f"{real}/{model}"})

    def responder(task):
        raise AiError("other", "this model does not accept that setting")

    set_responder(responder)
    results = smoke_test(cfg, env={})
    deep = [r for r in results if r.tier == "deep"]
    assert deep and not deep[0].ok and "key not found" in deep[0].detail
    routine = [r for r in results if r.tier == "routine"]
    assert routine and not routine[0].ok and "does not accept" in routine[0].detail


def test_the_last_smoke_test_is_remembered_until_ai_settings_change(env):
    ws, _ = env
    set_responder(connection_answer)
    assert untested_since_change(ws)
    record(ws, smoke_test(ws.config(env={}), env={}))
    assert not untested_since_change(ws)
    path = ws.config_dir / "ai.yaml"
    path.write_text(
        path.read_text(encoding="utf-8") + "\n# a comment changes nothing the test answered\n", encoding="utf-8"
    )
    assert not untested_since_change(ws)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"]["stub"]["models"]["default"] = "another-model"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert untested_since_change(ws)


def test_changed_settings_stop_new_work_until_restart(env):
    ws, store = env
    cfg = ws.config(env={})
    worker = Worker(ws, store, cfg, Events(), lambda: Router(cfg, store, env={}))
    path = ws.config_dir / "ai.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# edited while running\n", encoding="utf-8")
    assert worker.restart_needed is None and not worker.needs_restart()  # AI settings are taken in live
    path = ws.config_dir / "storage.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["export", "commit"], False), encoding="utf-8"
    )  # this one waits for a restart
    req = hand_in(ws, store, note="file this", now=NOW).request
    assert worker.run_pending() == 0
    assert worker.restart_needed == RESTART_NEEDED
    stored = store.read().get("request", req).data
    assert stored["state"] == "queued" and stored["waiting"] == RESTART_NEEDED


def test_a_live_change_saved_while_the_worker_checks_never_asks_for_a_restart(env):
    ws, store = env
    cfg = ws.config(env={})
    worker = Worker(ws, store, cfg, Events(), lambda: Router(cfg, store, env={}))
    path = ws.config_dir / "ai.yaml"
    taken_in = worker.apply_live

    def then_another_save() -> bool:
        result = taken_in()
        path.write_text(
            path.read_text(encoding="utf-8") + "\n# saved by a screen at the same moment\n", encoding="utf-8"
        )
        return result

    worker.apply_live = then_another_save
    assert not worker.needs_restart() and worker.restart_needed is None
    worker.apply_live = taken_in
    assert not worker.needs_restart() and worker.restart_needed is None


def test_the_same_answer_after_a_send_back_is_refused(env):
    ws, store = env
    cfg = ws.config(env={})
    same = {"summary": "Noted.", "ops": [{"op": "note", "text": "The reading is at the library."}]}
    asked = []

    def responder(task):
        asked.append(task.request)
        return json.dumps(same)

    set_responder(responder)
    req = hand_in(ws, store, note="note where the reading is", now=NOW).request
    cs = process(ws, store, cfg, Router(cfg, store, env={}), req, now=NOW)
    again = send_back(store, cs, "I meant the bookshop, not the library", now=NOW)
    assert process(ws, store, cfg, Router(cfg, store, env={}), again, now=NOW) is None
    assert any("same as the one the user sent back" in r for r in asked)
    assert "same answer again" in store.read().get("request", again).data["waiting"]


# ---- the provider's own reason, and the assistant's state ----------------------------------------------------


def test_a_failure_adds_the_providers_own_message(env):
    from engine.dispatcher import _ai_failure

    body = 'HTTP 401: {"error": {"message": "User not found.", "code": 401}}'
    assert _ai_failure(AiError("auth", body)).startswith("The AI account refused the key (User not found).")
    assert "(Bad request)" in _ai_failure(AiError("other", 'HTTP 400: {"message": "Bad request"}'))
    plain = _ai_failure(AiError("quota", "no credit left on this account " + "x" * 300))
    assert "(no credit left on this account x" in plain
    inside = plain[plain.index("(") + 1 : plain.index(")")]
    assert len(inside) == 200
    assert "(" not in _ai_failure(AiError("timeout"))


def test_a_service_s_own_words_that_name_a_service_never_reach_the_screen(env):
    """The reviewer saw the setup say a vendor's name beside a refused key. The words come from the service's own error
    body, so they are dropped when they name any service the catalog lists; the plain words of the failure's kind stay
    (sweep: the vendor-named key error)."""
    from engine.ai.smoke import _problem
    from engine.ai.task import provider_reason
    from engine.dispatcher import _ai_failure, failure_in_words
    from engine.setup import known_endpoints

    hosted = [e for e in known_endpoints() if e.get("base_url") and e.get("needs_key")]
    for entry in hosted:
        name = str(entry["name"]).split(" ")[0]
        body = f'HTTP 401: {{"error": {{"message": "{name} didn\'t accept this key"}}}}'
        assert provider_reason(body) == ""
        for said in (
            _ai_failure(AiError("auth", body)),
            failure_in_words(AiError("auth", body)),
            _problem(AiError("auth", body)),
        ):
            assert name.lower() not in said.lower()
            assert "(" not in said
    # Words that name no service are still the account's own and still shown.
    assert provider_reason('HTTP 401: {"error": {"message": "User not found."}}') == "User not found"


def test_the_assistants_state_follows_the_account_the_test_and_the_last_refusal(env, monkeypatch):
    from engine.ai.smoke import ai_state

    ws, store = env
    cfg = ws.config(env={})
    assert ai_state(ws, cfg, store) == ("stand_in", None)
    # From here the stand-in plays a real account, answering through the test responder.
    monkeypatch.setattr("engine.ai.smoke.stand_in", lambda cfg: False)
    assert ai_state(ws, cfg, store) == ("untested", None)
    set_responder(connection_answer)
    record(ws, smoke_test(cfg, env={}))
    assert ai_state(ws, cfg, store) == ("ok", None)

    def refuse(task):
        raise AiError("other", "x" * 500)

    set_responder(refuse)
    record(ws, smoke_test(cfg, env={}))
    state, detail = ai_state(ws, cfg, store)
    assert state == "failing" and detail and len(detail) == 200
    # The account in use changed since that failure: it no longer says anything about the new one.
    changed = _edited(ws, lambda data: data["providers"]["stub"]["models"].update(default="another-model"))
    assert ai_state(ws, changed, store) == ("untested", None)


def test_setup_counts_an_account_in_use_as_set_up_while_its_test_is_stale_and_not_as_skipped(env, monkeypatch):
    """S-1136: the AI step reads the one answer the status gives. An account in use whose settings changed since its
    last passing test is set up (the status says it needs a check), so no screen calls it skipped."""
    from engine import setup as first_run

    ws, store = env
    cfg = ws.config(env={})
    monkeypatch.setattr("engine.ai.smoke.stand_in", lambda cfg: False)
    first_run.skip(ws, "ai")
    mine = next(s for s in first_run.steps(ws, cfg, store) if s.id == "ai")
    assert (mine.done, mine.skipped) == (True, False)
    # No account at all is still not set up, and is still skipped when the person skipped it.
    monkeypatch.setattr("engine.ai.smoke.ai_state", lambda ws, cfg, store: ("not_set_up", None))
    mine = next(s for s in first_run.steps(ws, cfg, store) if s.id == "ai")
    assert (mine.done, mine.skipped) == (False, True)


def _edited(ws, change):
    """The workspace's settings after `change` was made to its ai.yaml (a dict), as loaded again."""
    path = ws.config_dir / "ai.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return ws.config(env={})


def _tested(ws, cfg):
    """What pressing Test does: the whole test is kept, and each account's own result with it."""
    from engine.ai.checked import remember

    results = smoke_test(cfg, env={})
    record(ws, results, cfg)
    remember(ws, cfg, results)


def test_a_change_that_does_not_touch_the_account_in_use_leaves_the_assistant_tested(env, monkeypatch):
    """The person's path: the assistant passed its test; they add a backup account and take it away again, rename the
    account and change a budget. None of that is a reason to say the connection hasn't been tested. Changing the
    account in use is, and pressing Test on that account's own row in Settings mends it."""
    from engine.ai.checked import remember
    from engine.ai.smoke import account_test, ai_state

    ws, store = env
    monkeypatch.setattr("engine.ai.smoke.stand_in", lambda cfg: False)
    set_responder(connection_answer)
    cfg = ws.config(env={})
    _tested(ws, cfg)
    assert ai_state(ws, cfg, store) == ("ok", None)

    def add_backup(data):
        data["providers"]["second"] = {"adapter": "stub", "models": {"default": "scripted"}}
        for tier in data["tiers"].values():
            if tier.get("use"):
                tier["fallback"] = ["second/default"]

    with_backup = _edited(ws, add_backup)
    assert ai_state(ws, with_backup, store) == ("ok", None), "a backup added is not a change to what was tested"
    set_responder(connection_answer)
    _tested(ws, with_backup)
    without = _edited(ws, lambda data: [t.update(fallback=[]) for t in data["tiers"].values()])
    assert ai_state(ws, without, store) == ("ok", None), "and taking it away again leaves the first test standing"

    renamed = _edited(ws, lambda data: data["providers"]["stub"].update(label="My assistant"))
    assert ai_state(ws, renamed, store) == ("ok", None)
    assert not untested_since_change(ws, renamed)

    changed = _edited(ws, lambda data: data["providers"]["stub"]["models"].update(default="another-model"))
    assert ai_state(ws, changed, store) == ("untested", None), "the account in use changed"
    results = account_test(changed, {}, "stub", store=store)
    remember(ws, changed, results)
    assert ai_state(ws, changed, store) == ("ok", None), "a Test on the account's own row mends it"


def test_a_passing_test_of_the_account_alone_clears_a_failing_whole_test(env, monkeypatch):
    from engine.ai.checked import remember
    from engine.ai.smoke import account_test, ai_state

    ws, store = env
    monkeypatch.setattr("engine.ai.smoke.stand_in", lambda cfg: False)
    cfg = ws.config(env={})

    def refuse(task):
        raise AiError("other", "no")

    set_responder(refuse)
    _tested(ws, cfg)
    assert ai_state(ws, cfg, store)[0] == "failing"
    set_responder(connection_answer)
    remember(ws, cfg, account_test(cfg, {}, "stub", store=store))
    assert ai_state(ws, cfg, store) == ("ok", None)


def test_no_account_for_any_tier_is_not_set_up(tmp_path):
    from engine.ai.smoke import ai_state

    ws = init_workspace(tmp_path / "fresh", git=False)
    store = Store(ws.db_path)
    assert ai_state(ws, ws.config(env={}), store) == ("not_set_up", None)
    store.close()


def test_the_smoke_test_says_where_a_refused_or_missing_key_was_read_from(env, tmp_path):
    ws, _ = env
    real, model, named = add_example_account(ws.config_dir / "ai.yaml")
    cfg = ws.config(env={}, flags={"ai.tiers.deep.use": f"{real}/{model}"})
    sources = [r.key_source for r in smoke_test(cfg, env={}) if r.tier == "deep"]
    assert sources and sources[0] == f"key from the secret named {named}"

    key_file = tmp_path / "key.txt"
    cfg = ws.config(
        env={}, flags={"ai.tiers.deep.use": f"{real}/{model}", f"ai.providers.{real}.auth": f"file:{key_file}"}
    )
    assert [r.key_source for r in smoke_test(cfg, env={}) if r.tier == "deep"][0] == f"key from the file {key_file}"

    class Refusing:
        def run(self, task, model_id):
            raise AiError("auth", "HTTP 401: provider text")

    key_file.write_text("the-secret-value\n", encoding="utf-8")
    results = smoke_test(cfg, env={}, adapter_factory=lambda *_: Refusing())
    deep = [r for r in results if r.tier == "deep"][0]
    assert deep.key_source == f"key from the file {key_file}"
    assert "the-secret-value" not in deep.detail + (deep.key_source or "")


def test_a_model_name_without_a_space_after_the_colon_is_explained(tmp_path):
    from engine.config import load_config

    (tmp_path / "ai.yaml").write_text(
        "providers:\n  acct:\n    adapter: stub\n    models: {small:vendor/model-id}\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="put a space after the colon: write 'small: vendor/model-id'"):
        load_config(tmp_path, env={})
