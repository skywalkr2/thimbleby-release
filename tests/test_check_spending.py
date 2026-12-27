"""What a check of a model really costs is counted and limited like ordinary work (S-2299), runs without a second go
(S-2300), keeps what it finished and can be stopped (S-2301): the real evaluator runs against a service on this
computer, on an account with a real price that is no flat plan."""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai import matrix, measure, pricing, spending, switch_check
from engine.ai.adapters import GENERIC_ADAPTER
from engine.cli import main
from engine.config import load_config
from engine.evaluate import evaluate, load_cases
from engine.pairs import evaluate_pairs, load_pairs, load_scenarios
from engine.replays import evaluate_replays
from engine.shipped import evaluation
from engine.skills import skills
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.fake_ai_service import FakeAi

#: What one answered call costs: the service says it read 10,000 tokens and wrote 1,000, at the prices below.
CALL = 10_000 * 4 / 1e6 + 1_000 * 20 / 1e6
REF = "paid/main"


@pytest.fixture
def ai() -> Iterator[FakeAi]:
    with FakeAi(read=10_000, written=1_000) as service:
        yield service


def workspace(
    tmp_path: Path, url: str, *, per_day: float = 1.0, flat: bool | None = None, ask_above: float = 5.0
) -> Any:
    """A workspace whose own account is the fake service, with a price for its model."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    path = ws.config_dir / "ai.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["providers"]["paid"] = {
        "adapter": GENERIC_ADAPTER,
        "base_url": url,
        "models": {"main": "m-1"},
        "allowed_data": ["open", "internal", "restricted"],
        **({} if flat is None else {"flat_rate": flat}),
    }
    raw.setdefault("prices", {})[REF] = {"input_per_million": 4.0, "output_per_million": 20.0}
    limits = {"per_day_usd": per_day, "per_month_usd": 300.0, "per_run_usd": 5.0, "confirm_above_usd": ask_above}
    raw["budgets"] = {**(raw.get("budgets") or {}), **limits}
    raw["evaluation"] = {**(raw.get("evaluation") or {}), "runs": 1}
    # The service says one count for every call, whatever it was sent: it stands for a price, not for a cut request.
    raw["estimates"] = {**(raw.get("estimates") or {}), "cut_share": 0}
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return ws


def spent(store: Store) -> float:
    cfg = load_config(store.path.parent / "config", env={})
    return spending.recorded(store, cfg, datetime.now(UTC))[0]


@pytest.fixture
def place(tmp_path: Path, ai: FakeAi) -> Iterator[Any]:
    """Makes the workspace with the settings a test asks for, and opens its store."""
    opened = []

    def make(**how: Any) -> tuple[Any, Store]:
        ws = workspace(tmp_path, ai.url, **how)
        opened.append(Store(ws.db_path))
        return ws, opened[0]

    yield make
    for store in opened:
        store.close()


def settings(ws: Any) -> Any:
    return load_config(ws.config_dir, env={})


def switch(ws: Any, store: Store, agreed: float | None = 50.0) -> None:
    """Everyday work was moved to the paid account, with the check the person agreed to waiting."""
    after = settings(ws)
    before = deepcopy(after)
    after.ai.tiers["routine"].use = REF
    path = ws.config_dir / "ai.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["tiers"]["routine"]["use"] = REF
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    found = switch_check.switches(before, after)
    switch_check.begin(store, found, [], check=True, agreed={"routine": agreed})


# ---- S-2299: what is really spent is counted, and the limits stop it


def test_the_limit_stops_a_real_check_with_the_true_amount_recorded(place, ai):
    ws, store = place(per_day=1.0)
    measure.begin(ws, [REF], {REF: 50.0})
    assert measure.run_waiting(ws, {}, store=store) == [REF]
    made = len(ai.requests)
    # The limit stopped it well before the end, and what was recorded is what the service charged for the calls.
    assert 0 < made < 40
    assert spent(store) == pytest.approx(made * CALL)
    assert spent(store) <= 1.0
    kept = measure.state_of(ws, REF)
    assert (kept["state"], kept["why"]) == (measure.FAILED, measure.LIMIT_DAY)
    assert spending.held(store) == []


def test_the_limit_stops_the_check_of_a_switch_with_the_true_amount_recorded(place, ai):
    ws, store = place(per_day=0.5)
    switch(ws, store)
    assert switch_check.run_waiting(ws, store, {}) == ["routine"]
    assert ai.requests and spent(store) == pytest.approx(len(ai.requests) * CALL) and spent(store) <= 0.5
    entry = switch_check.read(store)["routine"]
    assert entry["state"] == switch_check.SKIPPED and entry["unfinished"] and "used up" in entry["why"]


@pytest.mark.parametrize("run_set", [evaluate, evaluate_pairs, evaluate_replays])
def test_cases_pairs_and_replays_are_each_held_counted_and_stopped(place, ai, run_set):
    ws, store = place(per_day=0.2)
    template = DEMO_B if run_set is evaluate_replays else evaluation()
    meter = measure.Meter(store, settings(ws))
    held = []
    ai.each = lambda _n: held.append(sum(h.usd for h in spending.held(store)))
    report = run_set(template, account=REF, runs=1, env={}, ai_config=ws.config_dir / "ai.yaml", meter=meter)
    meter.release()
    assert ai.requests and all(amount > 0 for amount in held), "every call's estimate is held while it is out"
    assert spent(store) == pytest.approx(len(ai.requests) * CALL) and spent(store) <= 0.2
    assert meter.reason == measure.LIMIT_DAY and any(r.not_run for r in report.results)
    assert spending.held(store) == []


def test_the_persons_go_and_an_account_that_costs_nothing_are_two_facts(place):
    ws, _store = place()
    cfg = settings(ws)
    agreed = pricing.covered_by_the_persons_go(deepcopy(cfg))
    assert not pricing.is_flat(agreed, "paid"), "a go for a check never makes an account one that costs nothing"
    assert pricing.go_given(agreed) and not pricing.go_needed(agreed, pricing.UNKNOWN)
    assert not pricing.go_given(cfg) and "go" not in json.dumps(cfg.ai.budgets.model_dump(mode="json")).split('"')


def test_an_account_on_a_flat_plan_counts_toward_no_limit(place, ai):
    ws, store = place(per_day=0.5, flat=True)
    switch(ws, store)
    switch_check.run_waiting(ws, store, {})
    assert len(ai.requests) * CALL > 0.5 and spent(store) == 0.0


def test_comparisons_made_while_costs_read_nothing_are_cleared_of_it(place):
    ws, _store = place()
    skill = next(s.id for s in skills())
    today = datetime.now(UTC).date()
    old = {"runs": 4, "passes": 4, "cost_passing_usd": 0.0, "last": today.isoformat(), "sets": {}}
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    held = {"version": 1, "models": {"paid/m-1": {skill: old}}}
    (ws.private_dir / matrix.MATRIX_FILE).write_text(json.dumps(held), encoding="utf-8")

    def shown(cfg: Any) -> Any:
        found = matrix.standing(ws, cfg, "paid/m-1", program_version=None, current_sets={}, today=today)
        return next(s for s in found if s.skill.id == skill)

    cfg = settings(ws)
    assert (shown(cfg).runs, shown(cfg).cost_per_pass_usd) == (4, None), "the results stay; the cost isn't known"
    cfg.ai.providers["paid"].flat_rate = True
    assert shown(cfg).cost_per_pass_usd == 0.0


def test_an_evaluation_from_the_command_line_counts_in_the_workspace_it_is_run_for(place, ai, capsys):
    ws, store = place(per_day=0.2)
    command = ["evaluate", "-w", str(ws.root), "--from", str(evaluation()), "--account", REF, "--runs", "1"]
    main([*command, *(f"--case={case}" for case in switch_check.QUICK[:6])])
    assert ai.requests and spent(store) == pytest.approx(len(ai.requests) * CALL) and spent(store) <= 0.2
    assert "used up" in capsys.readouterr().err


# ---- S-2300: one go covers the whole check, and a case that didn't run is no failure


def test_no_case_of_an_agreed_check_waits_for_a_second_go(place, ai):
    ws, store = place(per_day=100.0, ask_above=0.0)
    report = check(ws, store)
    assert not any(r.not_run for r in report.results) and len(ai.requests) >= len(switch_check.QUICK)


def check(ws: Any, store: Store, **how: Any) -> Any:
    """The small check of a switch, by the real evaluator."""
    run = measure.metered(switch_check.evaluate_on, store, settings(ws), **how)
    kept = {"journal": how["journal"]} if "journal" in how else {}
    return run(REF, settings(ws), ws, {}, most_private="restricted", quick=True, **kept)


@pytest.mark.parametrize("status", [401, 503])
def test_a_check_the_service_never_answered_is_unfinished_not_failed(place, ai, status):
    ws, store = place(per_day=100.0)
    ai.status = status
    switch(ws, store)
    switch_check.run_waiting(ws, store, {})
    entry = switch_check.read(store)["routine"]
    assert (entry["state"], entry["failed"], entry["unfinished"]) == (switch_check.SKIPPED, [], True)
    assert runs_held(ws) == 0, "a case that didn't run says nothing about the model"
    assert status != 401 or spent(store) == 0.0, "a call the service refused outright costs nothing"


# ---- S-2301: finished cases are kept, a restart goes on within what was agreed, and Stop stops


def test_stop_ends_the_test_at_once_and_a_later_one_makes_only_the_rest(place, ai):
    ws, store = place(per_day=100.0)
    switch(ws, store)
    ai.each = lambda n: switch_check.stop(store, "routine") if n == 5 else None
    switch_check.run_waiting(ws, store, {})
    entry = switch_check.read(store)["routine"]
    assert len(ai.requests) == 5, "the call that was out when it was stopped is the last one"
    assert (entry["state"], entry["why"]) == (switch_check.SKIPPED, measure.STOPPED)
    assert spent(store) == pytest.approx(5 * CALL)


def test_a_check_cut_off_goes_on_with_only_what_is_missing_and_adds_nothing_twice(place, ai):
    ws, store = place(per_day=100.0)
    cfg = settings(ws)
    kept = measure.journal(ws, cfg, REF)
    stopping = []
    ai.each = lambda n: stopping.append(n) if n >= 6 else None
    first = check(ws, store, journal=kept, stop_asked=lambda: bool(stopping))
    finished = {r.case for r in first.results if not r.not_run}
    assert finished and len(finished) < len(switch_check.QUICK)
    runs_before = runs_held(ws)
    ai.each, before = None, len(ai.requests)
    # A new record is read from the disk, as the app does after a restart.
    again = measure.journal(ws, cfg, REF)
    assert len(again.results) == len(finished) and again.spent_usd == pytest.approx(before * CALL)
    second = check(ws, store, journal=again)
    assert not any(r.not_run for r in second.results) and len(second.results) == len(switch_check.QUICK)
    third = len(ai.requests)
    check(ws, store, journal=measure.journal(ws, cfg, REF))
    assert len(ai.requests) == third, "with everything finished, nothing is asked again"
    assert runs_held(ws) == runs_expected() and runs_before < runs_held(ws)


def runs_held(ws: Any) -> int:
    path = ws.private_dir / matrix.MATRIX_FILE
    models = json.loads(path.read_text(encoding="utf-8"))["models"] if path.is_file() else {}
    return sum(entry["runs"] for entry in models.get("paid/m-1", {}).values())


def runs_expected() -> int:
    """One run for each skill each case of the small set names."""
    template = evaluation()
    items = [*load_cases(template), *load_pairs(template), *load_scenarios(template)]
    return sum(len(i.get("skills") or []) for i in items if i["id"] in switch_check.QUICK)


@pytest.mark.parametrize(("agreed", "goes_on"), [(1.0, True), (0.3, False), (None, False)])
def test_after_a_restart_it_goes_on_only_while_the_agreed_amount_isnt_used_up(place, agreed, goes_on):
    ws, store = place(per_day=100.0)
    measure.begin(ws, [REF], {REF: agreed})
    measure._set(ws, REF, measure.MEASURING)
    measure.journal(ws, settings(ws), REF).cost("call-1", 0.3)
    measure.interrupted(ws, {})
    entry = measure.state_of(ws, REF)
    assert (measure.waiting(ws) == [REF]) is goes_on
    assert goes_on or (entry["state"], entry["why"]) == (measure.FAILED, measure.ASKS_AGAIN)

    switch(ws, store, agreed)
    entries = switch_check.read(store)
    entries["routine"]["started"] = True
    switch_check._write(store, entries)
    switch_check.journal(store, settings(ws), "routine", entries["routine"]).cost("call-1", 0.3)
    switch_check.interrupted(store, settings(ws))
    entry = switch_check.read(store)["routine"]
    assert (switch_check.waiting(store) == ["routine"]) is goes_on
    assert goes_on or (entry["state"], entry["why"]) == (switch_check.SKIPPED, measure.ASKS_AGAIN)


def test_what_goes_on_after_a_restart_never_passes_the_agreed_amount(place, ai):
    ws, store = place(per_day=100.0)
    measure.begin(ws, [REF], {REF: 0.5})
    measure._set(ws, REF, measure.MEASURING)
    measure.journal(ws, settings(ws), REF).cost("call-1", 0.3)
    measure.interrupted(ws, {})
    measure.run_waiting(ws, {}, store=store)
    entry = measure.state_of(ws, REF)
    assert (entry["state"], entry["why"]) == (measure.FAILED, measure.ASKS_AGAIN)
    assert 0 < len(ai.requests) <= 4 and 0.3 + len(ai.requests) * CALL <= 0.5 + CALL


def test_a_test_an_earlier_version_left_waiting_asks_again_instead_of_starting(place, ai):
    ws, store = place()
    app = create_app(ws, settings(ws), "t", start_worker=False)
    ws.private_dir.mkdir(parents=True, exist_ok=True)
    left = {REF: {"state": "waiting", "why": None, "at": "2026-01-01T00:00:00+00:00"}}
    (ws.private_dir / measure.STATE_FILE).write_text(json.dumps(left), encoding="utf-8")
    switch(ws, store)
    entries = switch_check.read(store)
    del entries["routine"]["agreed_usd"], entries["routine"]["go"]
    switch_check._write(store, entries)
    assert app.state.worker.measure_soon() is None and app.state.worker.check_switch_soon() is None
    assert ai.requests == [] and measure.state_of(ws, REF)["why"] == measure.ASKS_AGAIN
    assert switch_check.read(store)["routine"]["why"] == measure.ASKS_AGAIN


def test_the_small_check_covers_every_kind_of_work_and_every_skill():
    template = evaluation()
    cases, pairs = load_cases(template), [*load_pairs(template), *load_scenarios(template)]
    chosen = [i for i in (*cases, *pairs) if i["id"] in switch_check.QUICK]
    assert sorted(i["id"] for i in chosen) == sorted(switch_check.QUICK) and len(switch_check.QUICK) == 15
    assert {s for i in chosen for s in i["skills"]} == {s for i in (*cases, *pairs) for s in i.get("skills") or []}
    assert {i.get("task") for i in chosen if i in cases} == {i.get("task") for i in cases}


def test_the_small_check_costs_a_small_part_of_the_full_test(place):
    ws, _store = place()
    cfg = settings(ws)
    small, cases = switch_check.estimate(cfg, ws, REF, {}, most_private="restricted", quick=True)
    full = measure.estimate(cfg, ws, "paid", "main", {})
    assert cases == len(switch_check.QUICK) and small and full.usd and small < full.usd / 5


# ---- over the app's routes


@pytest.fixture
def client(place) -> Iterator[Any]:
    ws, store = place(per_day=100.0, ask_above=0.05)
    app = create_app(ws, settings(ws), "t", start_worker=False)
    with_token = TestClient(app)
    with_token.headers["Authorization"] = "Bearer t"
    base = settings(ws).server.base_path.rstrip("/") + "/api"
    yield ws, app, with_token, base, store


def body(client: TestClient, base: str, **more: Any) -> dict[str, Any]:
    return {"fingerprint": client.get(f"{base}/settings").json()["fingerprint"], "use": {"routine": "main"}, **more}


def test_a_switch_and_check_is_refused_without_the_persons_go_and_changes_nothing(client, ai):
    ws, app, http, base, store = client
    before = (ws.config_dir / "ai.yaml").read_text(encoding="utf-8")
    refused = http.post(f"{base}/ai/accounts/paid/switch-check", json=body(http, base))
    assert refused.status_code == 409 and "confirmation" in refused.json()["detail"]
    assert (
        (ws.config_dir / "ai.yaml").read_text(encoding="utf-8") == before
        and switch_check.read(store) == {}
        and not ai.requests
    )
    done = http.post(f"{base}/ai/accounts/paid/switch-check", json=body(http, base, confirmed=True))
    assert done.status_code == 200 and done.json()["checking"] is True
    app.state.worker._switching.join(timeout=60)
    assert len(ai.requests) >= len(switch_check.QUICK)


def test_a_running_test_shows_how_far_it_is_and_what_it_spent_and_can_be_stopped(client, ai):
    ws, app, http, base, store = client
    seen = {}

    def look(n: int) -> None:
        if n == 5:
            seen["row"] = row(http, base)
            seen["stop"] = http.post(f"{base}/ai/skills/paid/stop", json={"model": "main"}).json()

    ai.each = look
    started = http.post(f"{base}/ai/skills/paid/measure", json={"model": "main", "confirmed": True})
    assert started.status_code == 200, started.text
    app.state.worker._measuring.join(timeout=60)
    assert seen["stop"] == {"stopped": ["main"]} and len(ai.requests) == 5
    assert seen["row"]["measure"] == "measuring" and seen["row"]["measure_total"] > seen["row"]["measure_done"] > 0
    after = row(http, base)
    assert after["measure"] == "failed" and "You stopped it" in after["measure_why"]
    assert after["measure_spent_usd"] == pytest.approx(5 * CALL) == spent(store)
    # What is finished isn't paid for again: a new test is priced for the rest.
    estimate = http.post(f"{base}/ai/skills/paid/estimate", json={"model": "main"}).json()
    assert estimate["done"] == after["measure_done"]


def row(http: TestClient, base: str) -> dict[str, Any]:
    accounts = http.get(f"{base}/ai/skills").json()["accounts"]
    return next(m for a in accounts if a["name"] == "paid" for m in a["models"])


def test_a_running_check_of_a_switch_shows_what_it_spent_and_can_be_stopped(client, ai):
    ws, app, http, base, store = client
    seen = {}

    def look(n: int) -> None:
        if n == 4:
            seen["line"] = http.get(f"{base}/ai/switches").json()
            seen["stop"] = http.post(f"{base}/ai/switch/routine/stop").status_code

    ai.each = look
    done = http.post(f"{base}/ai/accounts/paid/switch-check", json=body(http, base, confirmed=True))
    assert done.status_code == 200, done.text
    app.state.worker._switching.join(timeout=60)
    (line,) = seen["line"]
    assert (line["account"], line["model"], line["checking"], line["total"]) == ("paid", "main", True, 15)
    assert seen["stop"] == 200 and len(ai.requests) == 4
    (after,) = http.get(f"{base}/ai/switches").json()
    assert after["checking"] is False and "You stopped it" in after["why"]
    assert after["spent_usd"] == pytest.approx(4 * CALL)
    assert http.post(f"{base}/ai/switch/routine/stop").status_code == 404
    assert settings(ws).ai.tiers["routine"].use == REF, "the switch stays"


# ---- S-2540: the check keeps to what was agreed while the settings change, and says what it cost


def change(ws: Any, **ai: Any) -> None:
    """Change the accounts file as the person does while a check runs."""
    path = ws.config_dir / "ai.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key, value in ai.items():
        raw[key] = {**raw[key], **value} if key == "budgets" else value(raw[key])
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def other_model(ws: Any) -> None:
    """The account's short name comes to stand for a dearer model."""

    def to_m2(providers: dict[str, Any]) -> dict[str, Any]:
        return {**providers, "paid": {**providers["paid"], "models": {"main": "m-2"}}}

    dear = {REF: {"input_per_million": 40.0, "output_per_million": 200.0}}
    change(ws, providers=to_m2, prices=lambda prices: {**prices, **dear})


def asked_models(ai: FakeAi) -> set[str]:
    return {request["model"] for request in ai.requests}


@pytest.mark.parametrize("kind", ["test", "switch"])
def test_a_model_changed_while_its_check_runs_ends_it_with_no_call_to_the_new_one(place, ai, kind):
    ws, store = place(per_day=100.0)
    ai.each = lambda n: other_model(ws) if n == 4 else None
    if kind == "test":
        measure.begin(ws, [REF], {REF: 50.0})
        measure.run_waiting(ws, {}, store=store)
        entry = measure.state_of(ws, REF)
    else:
        switch(ws, store)
        switch_check.run_waiting(ws, store, {})
        entry = switch_check.read(store)["routine"]
    assert asked_models(ai) == {"m-1"} and len(ai.requests) >= 4
    assert entry["why"] == measure.MODEL_CHANGED
    assert spent(store) == pytest.approx(len(ai.requests) * CALL)


@pytest.mark.parametrize("kind", ["test", "switch"])
@pytest.mark.parametrize("cut_off", [False, True])
def test_a_model_changed_before_its_check_starts_or_goes_on_asks_again(place, ai, kind, cut_off):
    ws, store = place(per_day=100.0)
    measure.begin(ws, [REF], {REF: 50.0})
    switch(ws, store)
    if cut_off:
        measure._set(ws, REF, measure.MEASURING)
        entries = switch_check.read(store)
        entries["routine"]["started"] = True
        switch_check._write(store, entries)
    other_model(ws)
    if cut_off:
        measure.interrupted(ws, {})
        switch_check.interrupted(store, settings(ws))
    if kind == "test":
        measure.run_waiting(ws, {}, store=store)
        entry = measure.state_of(ws, REF)
    else:
        switch_check.run_waiting(ws, store, {})
        entry = switch_check.read(store)["routine"]
    assert ai.requests == [] and entry["why"] == measure.MODEL_CHANGED


@pytest.mark.parametrize("kind", ["test", "switch"])
def test_a_daily_limit_lowered_while_a_check_runs_holds_from_its_next_call(place, ai, kind):
    ws, store = place(per_day=100.0)
    ai.each = lambda n: change(ws, budgets={"per_day_usd": 0.3}) if n == 3 else None
    if kind == "test":
        measure.begin(ws, [REF], {REF: 50.0})
        measure.run_waiting(ws, {}, store=store)
        assert measure.state_of(ws, REF)["why"] == measure.LIMIT_DAY
    else:
        switch(ws, store)
        switch_check.run_waiting(ws, store, {})
        assert "$0.30" in switch_check.read(store)["routine"]["why"]
    assert 3 <= len(ai.requests) <= 5 and spent(store) <= 0.3 + CALL


def test_a_model_with_no_known_price_leaves_runs_with_no_cost_and_says_the_cost_isnt_known(client, ai):
    ws, _app, http, base, store = client
    change(ws, prices=lambda prices: {k: v for k, v in prices.items() if k != REF})
    ai.each = lambda n: measure.stop(ws, [REF]) if n == 5 else None
    measure.begin(ws, [REF], {REF: None})
    assert row(http, base)["measure_cost_unknown"] is True, "before its first call too"
    measure.run_waiting(ws, {}, store=store)
    runs = [r.data for r in store.read().list("run")]
    assert len(runs) == 5 and {r["cost_usd"] for r in runs} == {None} and {r["task"] for r in runs} == {measure.TASK}
    told = row(http, base)
    assert (told["measure_spent_usd"], told["measure_cost_unknown"]) == (None, True)
    # The check of a switch is told the same way.
    switch(ws, store, None)
    ai.each = lambda n: switch_check.stop(store, "routine") if n == 8 else None
    switch_check.run_waiting(ws, store, {})
    [check_row] = http.get(f"{base}/ai/switches").json()
    assert (check_row["spent_usd"], check_row["cost_unknown"]) == (None, True)


def test_a_changed_model_is_told_in_words_with_what_the_test_of_the_earlier_one_cost(client, ai):
    ws, _app, http, base, store = client
    ai.each = lambda n: other_model(ws) if n == 4 else None
    measure.begin(ws, [REF], {REF: 50.0})
    measure.run_waiting(ws, {}, store=store)
    told = row(http, base)
    assert "uses another model now" in told["measure_why"]
    assert told["measure_spent_usd"] == pytest.approx(len(ai.requests) * CALL)
