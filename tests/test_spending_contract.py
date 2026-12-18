"""The spending boundary's contract (Batch 1C, design 6.16): a call cut off by the app's stop is never forgotten, an
unanswered call is counted as maybe charged and never claimed as charged exactly once, and the app's own limits are
kept apart from an account's credit or plan allowance at its service. No AI call is made."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from engine.ai import spending
from engine.legacy_names import private_dir
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
CONTEXT = WriteContext(actor="engine", trust="trusted", op="worker.resume")


@pytest.fixture
def store(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    cfg.ai.budgets.per_day_usd, cfg.ai.budgets.per_month_usd = 1.0, 10.0
    found = Store(ws.db_path, cfg=cfg)
    yield found, cfg
    found.close()


def notes(store) -> dict:
    return spending._noted(spending._key(store))


def stop_the_process(store) -> None:
    """What a stop leaves: the calls' in-memory holds are gone; their durable notes stay."""
    with spending.settling():
        spending._HELD.pop(spending._key(store), None)


def test_a_running_call_is_noted_and_its_note_goes_when_it_ends(store):
    store, cfg = store
    about = {"provider": "main", "model": "m-1", "tier": "routine", "request": "REQ-1"}
    hold = spending.admit(store, cfg.ai.budgets, "notes", 0.25, NOW, about=about)
    [noted] = notes(store).values()
    assert noted == {"kind": "notes", "usd": 0.25, "at": NOW.isoformat(), **about}
    spending.release(hold)
    assert notes(store) == {}
    assert spending.recover_interrupted(store, CONTEXT) == []


def test_a_call_the_stop_cut_off_is_recorded_once_as_maybe_charged_and_counts_toward_the_limits(store):
    """The cut-off call's estimate counts toward the limits at the next start, as a run that did no work: not a
    failure of the account and no try of its request, and never claimed as charged for certain."""
    store, cfg = store
    spending.admit(
        store,
        cfg.ai.budgets,
        "notes",
        0.4,
        NOW,
        about={"provider": "main", "model": "m-1", "tier": "routine", "request": "REQ-7"},
    )
    stop_the_process(store)
    assert spending.totals(store, NOW) == (0.0, 0.0)  # forgotten, before the recovery
    [run_id] = spending.recover_interrupted(store, CONTEXT)
    run = store.read().get("run", run_id).data
    assert run["outcome"] == "error" and run["error_kind"] == spending.INTERRUPTED and run["no_work"] is True
    assert run["cost_basis"] == spending.MAYBE_CHARGED and run["cost_usd"] == 0.4
    assert (run["provider"], run["model"], run["tier"], run["request"]) == ("main", "m-1", "routine", "REQ-7")
    assert spending.totals(store, NOW) == (0.4, 0.4)
    assert spending.may_have_been_charged(store, NOW) == (0.4, 0.4)
    # The retried call is admitted against what may already have been charged.
    with pytest.raises(spending.BudgetReached):
        spending.admit(store, cfg.ai.budgets, "notes", 0.7, NOW)
    assert spending.recover_interrupted(store, CONTEXT) == []  # once only
    assert not (private_dir(store.path.parent) / spending.IN_FLIGHT_FILE).exists()


def test_a_cut_off_call_with_no_known_price_is_recorded_without_inventing_an_amount(store):
    store, cfg = store
    spending.admit(store, cfg.ai.budgets, "notes", None, NOW, about={"provider": "main"})
    stop_the_process(store)
    [run_id] = spending.recover_interrupted(store, CONTEXT)
    run = store.read().get("run", run_id).data
    assert run["cost_usd"] is None and run["cost_basis"] == spending.MAYBE_CHARGED


def test_nothing_is_recorded_while_calls_of_this_process_are_running(store):
    """A note belongs to a stopped process only when nothing runs here: a running call's note is never taken for one
    a stop cut off."""
    store, cfg = store
    hold = spending.admit(store, cfg.ai.budgets, "notes", 0.1, NOW)
    assert spending.recover_interrupted(store, CONTEXT) == []
    assert len(notes(store)) == 1
    spending.release(hold)


def test_spending_past_the_estimate_is_counted_as_spent_and_the_next_call_waits(store):
    """A call that cost more than its estimate takes the total past the limit; the limit is a ceiling for what can be
    known before a call, so the next call is refused rather than any of it hidden."""
    store, cfg = store
    hold = spending.admit(store, cfg.ai.budgets, "notes", 0.2, NOW)
    run = {"task": "notes", "provider": "main", "model": "m", "tier": "routine", "outcome": "ok", "cost_usd": 1.3}
    spending.settle(store, hold, {**run, "started_at": NOW.isoformat()}, CONTEXT)
    assert spending.totals(store, NOW)[0] == pytest.approx(1.3)
    with pytest.raises(spending.BudgetReached, match="used up"):
        spending.admit(store, cfg.ai.budgets, "notes", 0.01, NOW)


def test_two_checks_finishing_together_each_keep_their_account(tmp_path, monkeypatch):
    """The kept checks were read, changed and written with no lock: two checks finishing at once each read the file
    before either wrote, and the second write lost the first account (A6, Batch 1C)."""
    import contextlib
    import threading

    from engine.ai import checked
    from engine.ai.smoke import SmokeResult
    from engine.config.schema import ProviderSettings

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    for name in ("first", "second"):
        cfg.ai.providers[name] = ProviderSettings(adapter="stub", models={"everyday": "x"})
    both_read = threading.Barrier(2)
    real_read = checked._read

    def slow_read(where):
        # No lock: both read before either writes. With it, the second waits for the first, and the barrier gives up.
        with contextlib.suppress(threading.BrokenBarrierError):
            both_read.wait(timeout=1)
        return real_read(where)

    monkeypatch.setattr(checked, "_read", slow_read)

    def check(name: str) -> None:
        result = SmokeResult("routine", name, True, True, "answered", ref=f"{name}/everyday", params=["notes", 0, 1])
        checked.remember(ws, cfg, [result])

    threads = [threading.Thread(target=check, args=(name,)) for name in ("first", "second")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    kept = real_read(ws)
    assert {"first/everyday", "second/everyday"} <= set(kept)


def test_a_run_committed_before_the_stop_took_its_note_away_is_not_counted_again(store, monkeypatch):
    """The stop came after the call's run was committed and before its note was taken away: the next start finds the
    run carrying the call's id and records nothing more, so the call is counted once (Batch 1C review, follow-up 3)."""
    store, cfg = store
    hold = spending.admit(store, cfg.ai.budgets, "notes", 0.3, NOW, about={"provider": "main"})
    monkeypatch.setattr(spending, "_note", lambda hold, gone=False: None)  # the stop: the note isn't taken away
    data = {"task": "notes", "provider": "main", "model": "m", "tier": "routine", "outcome": "ok", "cost_usd": 0.3}
    spending.settle(store, hold, {**data, "started_at": NOW.isoformat()}, CONTEXT)
    monkeypatch.undo()
    stop_the_process(store)
    assert len(notes(store)) == 1  # the note survived the stop
    assert spending.recover_interrupted(store, CONTEXT) == []
    assert spending.totals(store, NOW) == pytest.approx((0.3, 0.3))


def test_a_recovery_cut_short_before_its_notes_were_cleared_records_each_call_once(store, monkeypatch):
    """The stop came after the recovery recorded a cut-off call and before it cleared the notes: the next recovery
    finds that record and adds nothing, so the maybe-charged estimate is counted once."""
    from pathlib import Path

    store, cfg = store
    spending.admit(store, cfg.ai.budgets, "notes", 0.4, NOW, about={"provider": "main"})
    stop_the_process(store)
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: None)  # the stop: the notes stay
    [first] = spending.recover_interrupted(store, CONTEXT)
    monkeypatch.undo()
    assert len(notes(store)) == 1
    assert spending.recover_interrupted(store, CONTEXT) == []
    assert spending.totals(store, NOW) == pytest.approx((0.4, 0.4))
    assert store.read().get("run", first).data["cost_basis"] == spending.MAYBE_CHARGED  # still maybe, never certain


def test_a_call_whose_note_cant_be_written_never_starts_and_holds_nothing(store, monkeypatch):
    """The private folder can't be written (full, read-only or gone): a call that could be charged and then forgotten by
    a stop never starts. Nothing is held for it and nothing is noted (source review, finding 6)."""
    store, cfg = store

    def full(*_args, **_kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(spending, "write_whole", full)
    with pytest.raises(spending.NotNoted):
        spending.admit(store, cfg.ai.budgets, "notes", 0.3, NOW, about={"provider": "main"})
    monkeypatch.undo()
    assert notes(store) == {} and not spending._HELD.get(spending._key(store))
    assert spending.totals(store, NOW) == pytest.approx((0.0, 0.0))
    stop_the_process(store)
    assert spending.recover_interrupted(store, CONTEXT) == []  # nothing ran, so nothing is recorded as maybe charged
