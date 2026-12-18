"""The reading state every surface tells is one (design 6.32): in the shape of a held page on a large mailbox, the
setup step, the account card, Today (the notice and the snapshot) and the header agree on the phase, the hold's reason
and time, the last successful check and the queued sibling, at each moment. A successful current check never finishes
the older window; a failed one never moves the last successful check; a sibling waiting its turn never hides a hold.
Names and days come from the fixtures; no service is reached."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import setup
from engine.storage import WriteContext
from engine.watch import _record
from tests.test_first_sign_in import TOKEN, make
from tests.test_setup_reginald import _found

_CTX = WriteContext(actor="engine", trust="trusted", op="test.reading")
BASE = datetime.now(UTC).replace(microsecond=0)
RETRY = BASE + timedelta(seconds=90)
ABOUT, TAKEN = 56, 40


@pytest.fixture
def env(tmp_path, first_window_held):
    ws, cfg, store = make(tmp_path)
    yield ws, cfg, store
    store.close()


def _stamp(at):
    return at.isoformat()


def _first_reads(ws, cfg, store, at):
    """Both sources read once (the first window), their requests finished, with a reach chosen for each."""
    from engine.watch import refresh

    for source in ("m", "m2"):
        refresh(ws, store, cfg, source, at)
    with store.transaction() as tx:
        for req in store.read().list("request"):
            tx.update("request", req.id, {"state": "done"}, _CTX, read_version=req.version)
        for run in store.read().list("watch_run"):
            if not run.data.get("authorization"):
                continue
            auth = {**run.data["authorization"], "reach": {"days": 14, "max_items": 500, "granted_at": _stamp(at)}}
            tx.update("watch_run", run.id, {"authorization": auth}, _CTX, read_version=run.version)


def _older(store, source, value, *, finished=None):
    run = next(r for r in store.read().find("watch_run", {"source": source}) if r.data.get("looked_back_to"))
    changes = {"older_read": value, **({"older_finished_at": finished} if finished else {})}
    with store.transaction() as tx:
        tx.update("watch_run", run.id, changes, _CTX, read_version=run.version)


def _done(store, source, n):
    with store.transaction() as tx:
        for _ in range(n):
            tx.create(
                "request",
                {
                    "task": "notes",
                    "origin": "input",
                    "state": "done",
                    "intake": source,
                    "scope": "reach",
                    "created_at": _stamp(BASE),
                },
                _CTX,
            )


def _throttled(at=RETRY):
    return {
        "kind": "throttled",
        "at": _stamp(at),
        "stopped_at": _stamp(BASE),
        "since": "2000-01-01",
        "before": "2000-02-01",
        "left": 1,
        "tries": 0,
        "gave_up": False,
        "taken": TAKEN,
        "about": ABOUT,
        "reach": 14,
    }


def _queued():
    return {**_throttled(), "kind": "queued", "taken": 0, "at": None}


def _surfaces(ws, cfg, store, at):
    """What each surface says now: the account card, setup's step, Today's notice and snapshot, and the header."""
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    card = {s["id"]: s for s in client.get("/api/watch").json()}
    acq = client.get("/api/today/acquisition").json()
    step = setup.reading(ws, cfg, store, _found(ws, cfg, store), at)
    return {
        "card": {k: v["reading"] for k, v in card.items()},
        "setup": step.standing,
        "notice": client.get("/api/today/learning").json(),
        "today": acq["standing"],
        "header": client.get("/api/status").json()["assistant"]["reading"],
        "sources": {s["source"]: s for s in acq["sources"]},
    }


def _same_instant(a, b):
    return datetime.fromisoformat(str(a)) == datetime.fromisoformat(str(b))


def _agree_on_hold(shown):
    """Setup, Today, the header and the card name the same held source with the same reason and time."""
    for where in ("setup", "today", "header"):
        holds = shown[where]["held"]
        assert [h["source"] for h in holds] == ["m"], where
        assert holds[0]["why"] == "throttled", where
        assert _same_instant(holds[0]["until"], RETRY), where
    assert shown["card"]["m"]["phase"] == "held" and shown["card"]["m"]["why"] == "throttled"
    assert _same_instant(shown["card"]["m"]["until"], RETRY)
    assert shown["notice"]["state"] == "held" and _same_instant(shown["notice"]["until"], RETRY)


def test_a_held_inbox_and_its_queued_sibling_are_told_apart_on_every_surface(env):
    """C6 run A at 30 s: the inbox is held until the retry time, the sent mail waits its turn. The notice used to say
    "finding" with no time, the header nothing and the card two contradictory lines."""
    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    _done(store, "m", TAKEN)
    _older(store, "m", _throttled())
    _older(store, "m2", _queued())
    shown = _surfaces(ws, cfg, store, BASE)
    _agree_on_hold(shown)
    assert shown["notice"]["reason"] == "carry_on", "the hold is named, not masked by the queued sibling"
    for where in ("setup", "today", "header"):
        assert shown[where]["phase"] == "held" and shown[where]["queued"] == ["Other inbox"], where
    assert shown["card"]["m2"]["phase"] == "queued"
    assert (shown["card"]["m"]["taken"], shown["card"]["m"]["about"]) == (TAKEN, ABOUT)


def test_a_good_current_check_leaves_the_older_window_partial_and_the_last_check_is_that_one(env):
    """Three facts at once: the inbox's current check succeeded, its older mail is partly in with a retry time, and the
    sent-mail sibling is queued. None hides another, on any surface."""
    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    _done(store, "m", TAKEN)
    _older(store, "m", _throttled())
    _older(store, "m2", _queued())
    good = BASE + timedelta(seconds=30)
    _record(store, "m", good, time.monotonic(), "ok")
    shown = _surfaces(ws, cfg, store, good)
    _agree_on_hold(shown)
    card = shown["card"]["m"]
    assert card["check"] == "ok" and _same_instant(card["last_read_at"], good)
    assert card["window"] == "partial" and card["window_finished_at"] is None
    assert shown["sources"]["m"]["window"] == "partial"
    for where in ("setup", "today", "header"):
        assert _same_instant(shown[where]["last_read_at"], good), where
        assert shown[where]["queued"] == ["Other inbox"], where
    assert shown["card"]["m2"]["phase"] == "queued"


def test_a_failed_check_keeps_the_last_successful_check_as_it_was(env):
    """The service answers 503: the check fails, and the last successful check is the one before, on every surface."""
    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    _done(store, "m", TAKEN)
    _older(store, "m", _throttled())
    _older(store, "m2", _queued())
    good = BASE + timedelta(seconds=30)
    _record(store, "m", good, time.monotonic(), "ok")
    before = _surfaces(ws, cfg, store, good)
    _record(store, "m", good + timedelta(seconds=10), time.monotonic(), "failed", error_kind="outage")
    after = _surfaces(ws, cfg, store, good + timedelta(seconds=10))
    assert _same_instant(before["card"]["m"]["last_read_at"], after["card"]["m"]["last_read_at"])
    for where in ("setup", "today", "header"):
        assert _same_instant(after[where]["last_read_at"], good), where
    assert after["card"]["m"]["window"] == "partial"
    assert after["card"]["m"]["phase"] == "held" and _same_instant(after["card"]["m"]["until"], RETRY)


def test_the_window_turns_complete_only_when_the_held_work_finishes(env):
    """After the retry time the rest is read: the window is complete with its finished time, nothing is held or queued,
    and the notice says it is done."""
    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    _done(store, "m", TAKEN)
    _older(store, "m", _throttled())
    _older(store, "m2", _queued())
    mid = _surfaces(ws, cfg, store, BASE)
    assert mid["card"]["m"]["window"] == "partial" and mid["today"]["phase"] == "held"
    finished = _stamp(RETRY + timedelta(seconds=5))
    _done(store, "m", ABOUT - TAKEN)
    _done(store, "m2", 3)
    _older(store, "m", None, finished=finished)
    _older(store, "m2", None, finished=finished)
    _record(store, "m", RETRY + timedelta(seconds=6), time.monotonic(), "ok")
    shown = _surfaces(ws, cfg, store, RETRY + timedelta(seconds=6))
    for where in ("setup", "today", "header"):
        assert shown[where]["phase"] == "complete" and shown[where]["held"] == [], where
        assert shown[where]["queued"] == [] and shown[where]["partial"] == [], where
    for source in ("m", "m2"):
        assert shown["card"][source]["window"] == "complete" and shown["card"][source]["phase"] == "complete"
        assert _same_instant(shown["card"][source]["window_finished_at"], finished)
    assert shown["notice"]["state"] in ("done", None) or shown["notice"]["active"] is False


def test_a_check_the_service_asked_to_wait_on_is_a_hold_with_its_time_and_recovery_ends_it(env):
    """C4: the 503 with a retry time is a hold for the check (in the status: the header and the card), the last
    successful check is the one before it, and the next good check ends the hold with a new last check."""
    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    for source in ("m", "m2"):
        _record(store, source, BASE + timedelta(seconds=5), time.monotonic(), "ok")
    _record(
        store, "m", BASE + timedelta(seconds=20), time.monotonic(), "throttled", retry_at=_stamp(RETRY), wait_seconds=90
    )
    held = _surfaces(ws, cfg, store, BASE + timedelta(seconds=21))
    for where in ("setup", "today", "header"):
        assert held[where]["phase"] == "held", where
        assert [(h["source"], h["why"]) for h in held[where]["held"]] == [("m", "check_throttled")], where
        assert _same_instant(held[where]["held"][0]["until"], RETRY), where
        assert _same_instant(held[where]["last_read_at"], BASE + timedelta(seconds=5)), where
    assert held["card"]["m"]["phase"] == "held" and held["card"]["m2"]["phase"] == "complete"
    assert held["notice"]["active"] is False, "a transient retry is not a line or a notice on Today"
    good = BASE + timedelta(seconds=100)
    _record(store, "m", good, time.monotonic(), "ok")
    after = _surfaces(ws, cfg, store, good)
    for where in ("setup", "today", "header"):
        assert after[where]["phase"] == "complete" and after[where]["held"] == [], where
        assert _same_instant(after[where]["last_read_at"], good), where


def test_a_source_turned_off_is_off_never_counted_as_read_and_takes_no_part_in_the_standing(env):
    """A source the person turned off or left out is quiet, but it is not "complete": nothing reads it, so nothing may
    count it as covered (the briefing reads this state). The others' standing is theirs alone."""
    from engine import acquisition

    ws, cfg, store = env
    _first_reads(ws, cfg, store, BASE)
    off, on = cfg.watch.sources[0], cfg.watch.sources[1]
    cfg.watch.sources[0] = off.model_copy(update={"enabled": False})
    found = acquisition.snapshot(store, cfg, BASE + timedelta(seconds=5))
    phases = {p.source: p.phase for p in found.sources}
    assert phases[off.id] == "off"
    assert phases[on.id] != "off"
    standing = acquisition._standing(found.sources)
    assert off.label not in [h.label for h in standing.held] + standing.queued + standing.partial
