"""The check that comes with a switch of a tier's account or model (design 6.16, 6.22): offered with its cost, run on
the new choice in the background, and a failure is a Today line with Switch back and Keep it. The cases and their
scoring are the real harness with the stand-in AI; only which cases run and which one is made to fail is set here."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

import pytest
import yaml
from fastapi.testclient import TestClient

import engine.evaluate as ev
from api.app import create_app
from engine.ai import switch_check
from engine.config import load_config
from engine.evaluate import Report, estimate_cases, evaluate, load_cases
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

REAL_ESTIMATE = switch_check.estimate

OTHER = "other"
CASES = ("close-action",)


def case_title(case_id):
    case = next(c for c in load_cases(DEMO_B) if c["id"] == case_id)
    return str(case.get("title") or case["id"])


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A workspace with two accounts, `stub` doing the work and `other` ready to take it, and a client on its app."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["providers"]["stub"]["flat_rate"] = False  # these tests spend money: a flat plan's cost never counts
    raw["providers"][OTHER] = {
        "adapter": "stub",
        "flat_rate": False,
        "models": {"default": "other-a", "harder": "other-b"},
        "allowed_data": ["open", "internal", "restricted"],
    }
    raw["prices"] = {f"{OTHER}/default": {"input_per_million": 1.0, "output_per_million": 1.0}}
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    store.close()
    app = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(app)
    client.headers["Authorization"] = "Bearer t"
    # The estimate prices a few real packets; its own test covers that, here it is a number.
    monkeypatch.setattr(switch_check, "estimate", lambda cfg, ws, ref, **_: (0.5, 40))
    return ws, app, client


def passing(account, cfg, ws, env):
    return evaluate(DEMO_B, stub=True, runs=1, env={}, only=list(CASES))


def failing_one(monkeypatch, case_id):
    """Evaluate the same cases, with one made to expect what nothing produces."""
    original = ev.load_cases

    def corrupted(template):
        return [
            {**c, "expect": [*c.get("expect", []), {"op": "action.add", "text_has": ["never-present"]}]}
            if c["id"] == case_id
            else c
            for c in original(template)
        ]

    monkeypatch.setattr(ev, "load_cases", corrupted)
    return passing


def api(client, ws):
    return load_config(ws.config_dir, env={}).server.base_path.rstrip("/") + "/api"


def fingerprint(client, ws):
    return client.get(f"{api(client, ws)}/settings").json()["fingerprint"]


def switch_body(client, ws, **more):
    """A switch of both kinds of work, with the person's go for what its check costs."""
    body = {"fingerprint": fingerprint(client, ws), "use": {"routine": "default", "deep": "harder"}, "confirmed": True}
    return body | more


def used(ws):
    tiers = load_config(ws.config_dir, env={}).ai.tiers
    return {name: tier.use for name, tier in tiers.items()}


def today_lines(client, ws):
    return [x for x in client.get(f"{api(client, ws)}/today/queue").json() if x["kind"] == "switch_failed"]


def finish(app):
    thread = app.state.worker._switching
    if thread is not None:
        thread.join(timeout=60)
        assert not thread.is_alive()


def start_check(client, ws, app, evaluator, **more):
    switch_check_route = f"{api(client, ws)}/ai/accounts/{OTHER}/switch-check"
    mp = more.pop("monkeypatch")
    mp.setattr(switch_check, "evaluate_on", evaluator)
    done = client.post(switch_check_route, json=switch_body(client, ws, **more))
    assert done.status_code == 200, done.text
    finish(app)
    return done.json()


# ---- what is a switch ----------------------------------------------------------------------------


def test_only_a_tier_that_had_an_account_and_now_has_another_account_or_model_is_switching(env):
    ws, _app, _client = env
    before = load_config(ws.config_dir, env={})
    after = deepcopy(before)
    assert switch_check.switches(before, after) == []
    after.ai.tiers["routine"].use = f"{OTHER}/default"
    assert [(s.tier, s.after) for s in switch_check.switches(before, after)] == [("routine", f"{OTHER}/default")]
    again = deepcopy(before)
    short = again.ai.tiers["deep"].use.partition("/")[2]
    again.ai.providers["stub"].models[short] = "another-model-id"
    assert sorted(s.tier for s in switch_check.switches(before, again)) == ["deep", "routine"]
    fresh = deepcopy(before)
    fresh.ai.tiers["routine"].use = ""
    assert switch_check.switches(fresh, after) == [], "a tier that had no account is being set up, not switched"


# ---- offered with its cost -----------------------------------------------------------------------


def test_a_change_that_switches_is_offered_a_check_with_its_cost_and_one_that_does_not_is_not(env, monkeypatch):
    monkeypatch.setenv("SOME_KEY", "a-made-up-key")
    ws, _app, client = env
    base = api(client, ws)
    offer = client.post(f"{base}/ai/accounts/{OTHER}/switch-estimate", json=switch_body(client, ws)).json()
    assert offer["offered"] is True and offer["usd"] == 0.5 * 2 and offer["cases"] == 40
    key = {"fingerprint": fingerprint(client, ws), "key_ref": "env:SOME_KEY"}
    assert client.post(f"{base}/ai/accounts/{OTHER}/switch-estimate", json=key).json()["offered"] is False


def test_the_offer_is_off_when_checks_on_a_switch_are_off(env):
    ws, _app, client = env
    base = api(client, ws)
    saved = client.post(
        f"{base}/settings",
        json={
            "changes": {"dispatch.knowledge.check_on_switch": False},
            "reset": [],
            "fingerprint": fingerprint(client, ws),
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["needs_restart"] is False, "the setting is read at the moment of use"
    offer = client.post(f"{base}/ai/accounts/{OTHER}/switch-estimate", json=switch_body(client, ws)).json()
    assert offer["offered"] is False


def test_the_estimate_prices_a_few_real_packets_and_scales_with_the_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "ESTIMATE_SAMPLE", 2)
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "prices: {}", "prices: {stub/default: {input_per_million: 100, output_per_million: 100}}"
        ),
        encoding="utf-8",
    )
    once, cases = estimate_cases(DEMO_B, account="stub/default", runs=1, ai_config=path, env={})
    twice, _ = estimate_cases(DEMO_B, account="stub/default", runs=2, ai_config=path, env={})
    assert once and once > 0 and twice == pytest.approx(once * 2)
    assert cases >= len(load_cases(DEMO_B))
    unpriced, _ = estimate_cases(DEMO_B, account="stub/default", runs=1, env={})
    assert unpriced is None, "a choice with no known price is estimated as none, never as free"


def test_the_estimate_is_corrected_by_what_the_workspace_measured_about_the_account(tmp_path, monkeypatch):
    from engine.ai import calibration
    from engine.ai.checked import Folder

    monkeypatch.setattr(ev, "ESTIMATE_SAMPLE", 2)
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "prices: {}", "prices: {stub/default: {input_per_million: 100, output_per_million: 0}}"
        ),
        encoding="utf-8",
    )
    unmeasured, _ = estimate_cases(DEMO_B, account="stub/default", runs=1, ai_config=path, env={}, calibrated_by=ws)
    # The account's model counts twice what the app does: every packet is priced at about twice its own count.
    folder = Folder(ws.private_dir)
    calibration.record_check(folder, "stub", "stub", counted=2 * calibration.estimate_tokens(4000), sample_chars=4000)
    doubled, _ = estimate_cases(DEMO_B, account="stub/default", runs=1, ai_config=path, env={}, calibrated_by=ws)
    assert unmeasured and doubled == pytest.approx(unmeasured * 2, rel=0.01)
    # And the program adds a fixed amount to every request, which only makes it dearer.
    calibration.record_overhead(folder, "stub", reported=5000, text_tokens=0)
    measured, _ = estimate_cases(DEMO_B, account="stub/default", runs=1, ai_config=path, env={}, calibrated_by=ws)
    assert measured and measured > doubled
    # Without the workspace to read, the practice one has measured nothing, so it is priced as before.
    alone, _ = estimate_cases(DEMO_B, account="stub/default", runs=1, ai_config=path, env={})
    assert alone == pytest.approx(unmeasured)


def test_the_switch_estimate_reads_the_workspaces_measurements(env, monkeypatch):
    import engine.evaluate as ev

    seen = {}

    def priced(*args, **kwargs):
        seen.update(kwargs)
        return 1.0, 10

    ws = env[0]
    cfg = load_config(ws.config_dir, env={})
    monkeypatch.setattr(ev, "estimate_cases", priced)
    REAL_ESTIMATE(cfg, ws, "acct/m")
    assert seen["calibrated_by"] is ws


def test_an_estimate_whose_practice_workspace_cant_be_made_is_unknown_not_a_crash(tmp_path, monkeypatch):
    from engine.storage import StoreError

    def refuse(*args, **kwargs):
        raise StoreError("enable the record plugins before importing: example/reminder")

    monkeypatch.setattr(ev, "init_workspace", refuse)
    price, cases = estimate_cases(DEMO_B, account="stub/default", runs=1, env={})
    assert price is None and cases >= len(load_cases(DEMO_B))


def cut_short(store):
    """Leave the check of routine work as a stop of the app does: started, and not finished."""
    entries = switch_check.read(store)
    entries["routine"]["started"] = True
    switch_check._write(store, entries)


# ---- the person's path ---------------------------------------------------------------------------


def test_a_check_that_passes_keeps_the_switch_and_leaves_nothing_on_today(env, monkeypatch):
    ws, app, client = env
    done = start_check(client, ws, app, passing, monkeypatch=monkeypatch)
    assert done["checking"] is True
    assert used(ws) == {"routine": f"{OTHER}/default", "deep": f"{OTHER}/harder"}
    assert today_lines(client, ws) == []
    assert {t: e["state"] for t, e in switch_check.read(app.state.worker.store).items()} == {
        "routine": "passed",
        "deep": "passed",
    }


def test_a_check_that_fails_is_a_line_naming_what_failed_and_switch_back_restores_the_earlier_choice(env, monkeypatch):
    ws, app, client = env
    before = used(ws)
    start_check(client, ws, app, failing_one(monkeypatch, CASES[0]), monkeypatch=monkeypatch)
    assert used(ws) != before, "the switch is made at once; the check follows it"
    lines = today_lines(client, ws)
    assert {x["tier"] for x in lines} == {"routine", "deep"}
    line = next(x for x in lines if x["tier"] == "routine")
    assert (line["group"], line["account"], line["text"], line["count"]) == ("risk", OTHER, "stub", 1)
    assert line["names"] == [case_title(CASES[0])] and not line["check_failed"]
    base = api(client, ws)
    back = client.post(f"{base}/ai/switch/routine/back", json={"fingerprint": fingerprint(client, ws)})
    assert back.status_code == 200, back.text
    assert used(ws)["routine"] == before["routine"] and used(ws)["deep"] == f"{OTHER}/harder"
    assert [x["tier"] for x in today_lines(client, ws)] == ["deep"], "only the tier switched back is settled"


def test_keep_it_leaves_the_switch_and_clears_the_line(env, monkeypatch):
    ws, app, client = env
    start_check(client, ws, app, failing_one(monkeypatch, CASES[0]), monkeypatch=monkeypatch)
    now = used(ws)
    base = api(client, ws)
    assert client.post(f"{base}/ai/switch/routine/keep").status_code == 200
    assert client.post(f"{base}/ai/switch/deep/keep").status_code == 200
    assert today_lines(client, ws) == [] and used(ws) == now
    assert client.post(f"{base}/ai/switch/routine/keep").status_code == 404


def test_switch_without_checking_changes_it_at_once_and_runs_nothing(env, monkeypatch):
    ws, app, client = env
    ran = []
    monkeypatch.setattr(switch_check, "evaluate_on", lambda *a: ran.append(a))
    done = client.post(f"{api(client, ws)}/ai/accounts/{OTHER}", json=switch_body(client, ws))
    assert done.status_code == 200, done.text
    finish(app)
    assert used(ws) == {"routine": f"{OTHER}/default", "deep": f"{OTHER}/harder"}
    assert ran == [] and switch_check.read(app.state.worker.store) == {} and today_lines(client, ws) == []


def test_a_new_switch_supersedes_an_earlier_failed_one(env, monkeypatch):
    ws, app, client = env
    start_check(client, ws, app, failing_one(monkeypatch, CASES[0]), monkeypatch=monkeypatch)
    assert today_lines(client, ws)
    done = client.post(
        f"{api(client, ws)}/ai/accounts/stub",
        json={"fingerprint": fingerprint(client, ws), "use": {"routine": "default", "deep": "default"}},
    )
    assert done.status_code == 200, done.text
    assert today_lines(client, ws) == []


def test_a_change_of_a_used_accounts_model_is_a_switch_and_back_restores_it_for_that_work_alone(env, monkeypatch):
    ws, app, client = env
    stub_models = dict(load_config(ws.config_dir, env={}).ai.providers["stub"].models)
    changed = {k: f"{v}-next" for k, v in stub_models.items()}
    route = f"{api(client, ws)}/ai/accounts/stub"
    offer = client.post(
        f"{route}/switch-estimate", json={"fingerprint": fingerprint(client, ws), "models": changed}
    ).json()
    assert offer["offered"] is True
    monkeypatch.setattr(switch_check, "evaluate_on", failing_one(monkeypatch, CASES[0]))
    body = {"fingerprint": fingerprint(client, ws), "models": changed, "confirmed": True}
    done = client.post(f"{route}/switch-check", json=body)
    assert done.status_code == 200, done.text
    finish(app)
    assert load_config(ws.config_dir, env={}).ai.providers["stub"].models == changed
    assert today_lines(client, ws)
    back = client.post(f"{api(client, ws)}/ai/switch/routine/back", json={"fingerprint": fingerprint(client, ws)})
    assert back.status_code == 200, back.text
    # Harder work uses the same entry, so it keeps the new model, and the answer says so.
    ai = load_config(ws.config_dir, env={}).ai
    in_use = {tier: ai.providers["stub"].models[s.use.partition("/")[2]] for tier, s in ai.tiers.items()}
    assert in_use == {"routine": stub_models["default"], "deep": changed["default"]}
    assert len(back.json()["warnings"]) == 1 and "harder work" in back.json()["warnings"][0]


def test_back_on_one_kind_of_work_leaves_a_model_added_later_for_the_other(env, monkeypatch):
    """Everyday work moved to a new model and its check failed; later a stronger model was added for harder work. Back
    on everyday work restores its own entry and nothing else."""
    ws, app, client = env
    route = f"{api(client, ws)}/ai/accounts/{OTHER}"
    client.post(route, json=switch_body(client, ws))  # both kinds of work are on this account, each on its own model
    monkeypatch.setattr(switch_check, "evaluate_on", failing_one(monkeypatch, CASES[0]))
    models = {"default": "other-a-next", "harder": "other-b"}
    body = {"fingerprint": fingerprint(client, ws), "models": models, "confirmed": True}
    assert client.post(f"{route}/switch-check", json=body).status_code == 200
    finish(app)
    later = {"fingerprint": fingerprint(client, ws), "models": {**models, "best": "other-c"}, "use": {"deep": "best"}}
    assert client.post(route, json=later).status_code == 200
    assert f"{OTHER}/default" not in load_config(ws.config_dir, env={}).ai.prices, "its price went with the model"
    back = client.post(f"{api(client, ws)}/ai/switch/routine/back", json={"fingerprint": fingerprint(client, ws)})
    assert back.status_code == 200, back.text
    ai = load_config(ws.config_dir, env={}).ai
    assert ai.providers[OTHER].models == {"default": "other-a", "harder": "other-b", "best": "other-c"}
    assert used(ws) == {"routine": f"{OTHER}/default", "deep": f"{OTHER}/best"} and back.json()["warnings"] == []
    assert ai.prices[f"{OTHER}/default"].input_per_million == 1.0, "the model's price is back with it"


def test_a_check_that_cannot_finish_is_a_failed_line_never_a_pass(env, monkeypatch):
    """A check that raises is not a pass and not a failed score, so Today does not ask to switch back."""
    ws, app, client = env

    def broken(account, cfg, ws, env):
        raise RuntimeError("the account went away")

    start_check(client, ws, app, broken, monkeypatch=monkeypatch)
    assert today_lines(client, ws) == []
    entries = switch_check.read(app.state.worker.store)
    assert entries
    assert all(e["state"] == "skipped" and e["unfinished"] for e in entries.values())
    assert all(e["state"] != "passed" for e in entries.values())


def test_a_check_cut_short_by_a_restart_goes_on_by_itself_on_what_was_agreed(env, monkeypatch):
    ws, app, client = env
    worker = app.state.worker
    before = load_config(ws.config_dir, env={})
    after = deepcopy(before)
    after.ai.tiers["routine"].use = f"{OTHER}/default"
    found = switch_check.switches(before, after)
    switch_check.begin(worker.store, found, [], check=True, agreed={"routine": 0.5})
    cut_short(worker.store)
    monkeypatch.setattr(switch_check, "evaluate_on", passing)
    thread = worker.check_switch_soon()
    assert thread is not None
    thread.join(timeout=60)
    assert switch_check.read(worker.store)["routine"]["state"] == "passed"
    assert worker.check_switch_soon() is None, "nothing waits any more"


def test_a_failed_line_waits_across_a_restart_because_it_is_kept_on_this_computer(env, monkeypatch):
    ws, app, client = env
    start_check(client, ws, app, failing_one(monkeypatch, CASES[0]), monkeypatch=monkeypatch)
    assert (ws.root / ".thimbleby" / switch_check.STATE_FILE).is_file()
    fresh = Store(ws.db_path, cfg=ws.config(env={}))
    try:
        assert sorted(switch_check.failed(fresh)) == ["deep", "routine"]
    finally:
        fresh.close()


def test_a_check_is_a_report_of_the_same_cases_cockpit_evaluate_runs():
    report = evaluate(DEMO_B, stub=True, runs=1, env={}, only=list(CASES))
    assert isinstance(report, Report) and report.pass_rate() == 1.0


def test_the_check_runs_the_learning_pairs_with_the_cases_and_prices_them(env, monkeypatch):
    import engine.pairs as pairs
    from engine.evaluate import RunResult

    ws = env[0]
    cfg = load_config(ws.config_dir, env={})
    monkeypatch.setattr(ev, "evaluate", lambda *a, **k: Report("acct/m", 1, [RunResult("case-a", 1, True)]))
    monkeypatch.setattr(pairs, "evaluate_pairs", lambda *a, **k: Report("acct/m", 1, [RunResult("pair-b", 1, False)]))
    report = switch_check.evaluate_on("acct/m", cfg, ws, {})
    assert report.cases() == ["case-a", "pair-b"] and report.pass_rate() == 0.5
    first = pairs.load_pairs(switch_check._template())[0]
    assert switch_check.titles(ws)[first["id"]] == first["title"]
    monkeypatch.setattr(ev, "estimate_cases", lambda *a, **k: (1.0, 10))
    price, count = REAL_ESTIMATE(cfg, ws, "acct/m")
    every = len(pairs.load_pairs(switch_check._template())) + len(pairs.load_scenarios(switch_check._template()))
    assert count == 10 + every and price == pytest.approx(1.0 + 0.1 * switch_check.PAIR_CALLS * every)


def test_the_check_adds_its_runs_to_the_capability_matrix_for_the_cases_and_the_pairs_apart(env, monkeypatch):
    import json

    import engine.pairs as pairs
    from engine.ai import matrix
    from engine.evaluate import RunResult
    from engine.skills import skills as skill_list

    ws = env[0]
    cfg = load_config(ws.config_dir, env={})
    one, two = [s.id for s in skill_list()][:2]
    ref = "acct/model-a"
    cases = Report(
        ref, 1, [RunResult("case-a", 1, True, models=[ref])], case_set={"case-a": [one]}, kind="cases", template="x"
    )
    learning = Report(
        ref, 1, [RunResult("pair-b", 1, False, models=[ref])], case_set={"pair-b": [two]}, kind="pairs", template="x"
    )
    monkeypatch.setattr(ev, "evaluate", lambda *a, **k: cases)
    monkeypatch.setattr(pairs, "evaluate_pairs", lambda *a, **k: learning)
    assert not (ws.private_dir / matrix.MATRIX_FILE).exists()
    switch_check.evaluate_on(ref, cfg, ws, {})
    stored = json.loads((ws.private_dir / matrix.MATRIX_FILE).read_text(encoding="utf-8"))["models"][ref]
    assert (stored[one]["runs"], stored[one]["passes"]) == (1, 1) and set(stored[one]["sets"]) == {"cases:x"}
    assert (stored[two]["runs"], stored[two]["passes"]) == (1, 0) and set(stored[two]["sets"]) == {"pairs:x"}


def test_a_checks_cost_is_on_the_spending_meter_and_a_day_at_its_limit_holds_further_checks(env, monkeypatch):
    """The app's own checks count toward the limits like other work: the first check's cost lands as runs the daily
    total adds up, and with the day's limit used up the next check is not made and reads as one that could not
    finish, with the words other work gets at that limit."""
    from engine.ai import measure
    from engine.evaluate import RunResult
    from engine.today_queue import queue

    ws, app, _client = env
    worker = app.state.worker
    store, cfg = worker.store, load_config(ws.config_dir, env={})
    limit = cfg.ai.budgets.per_day_usd
    made = []

    def spending(account, cfg, ws, env, meter=None):
        results = []
        for n in range(2):
            if meter.stops():
                results.append(ev.stopped("close-action", n))
                continue
            made.append(account)
            results.append(RunResult("close-action", n, True, cost_usd=limit / 2, accounts=[account], seconds=1.0))
            meter.count(results[-1])
        return Report(account, 1, results)

    before = deepcopy(cfg)
    after = deepcopy(cfg)
    after.ai.tiers["routine"].use = f"{OTHER}/default"
    after.ai.tiers["deep"].use = f"{OTHER}/harder"
    found = switch_check.switches(before, after)
    assert len(found) == 2
    switch_check.begin(store, found, [], check=True)
    switch_check.run_waiting(ws, store, {}, evaluator=spending)
    entries = switch_check.read(store)
    assert sorted(e["state"] for e in entries.values()) == ["passed", "skipped"]
    spent = measure.spend(store, cfg).today_usd
    assert spent >= limit, "the first check's cost is on the same meter as other work"
    stopped = [e for e in entries.values() if e["state"] == "skipped"]
    assert len(made) == 2, "after the limit, no case of the next check is made"
    [held] = stopped
    assert held["unfinished"] and "Paused until tomorrow" in held["why"]
    assert not any(x.kind == "switch_failed" for x in queue(ws, store, cfg, datetime.now(UTC)))


def test_a_check_of_an_account_that_can_see_no_case_is_skipped_and_today_offers_access(env, monkeypatch):
    """An open-only account is not scored, and nothing is sent. Today offers the same access line as a stored No."""
    from engine.today_queue import queue

    ws, app, _client = env
    raw = yaml.safe_load((ws.config_dir / "ai.yaml").read_text(encoding="utf-8"))
    raw["providers"][OTHER]["allowed_data"] = ["open"]
    (ws.config_dir / "ai.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = app.state.worker.store
    before = deepcopy(cfg)
    after = deepcopy(cfg)
    after.ai.tiers["routine"].use = f"{OTHER}/default"
    after.ai.tiers["deep"].use = f"{OTHER}/harder"
    switch_check.begin(store, switch_check.switches(before, after), [], check=True)
    called = []

    def watcher(account, cfg, ws, env):
        called.append(account)
        return passing(account, cfg, ws, env)

    monkeypatch.setattr(switch_check, "evaluate_on", watcher)
    switch_check.run_waiting(ws, store, {})
    assert called == []
    entries = switch_check.read(store)
    assert entries and all(
        e["state"] == "skipped" and e["unfinished"] and e.get("why") == "not_allowed" for e in entries.values()
    )
    lines = queue(ws, store, cfg, datetime.now(UTC))
    assert not any(line.kind == "switch_failed" for line in lines)
    access = [line for line in lines if line.kind == "work_access"]
    assert [line.account for line in access] == [OTHER]


def test_the_real_check_takes_a_meter_so_the_wrapper_hands_it_one():
    """`metered` only passes a meter to an evaluator that takes one; the app's own check must be one."""
    import inspect

    assert "meter" in inspect.signature(switch_check.evaluate_on).parameters
