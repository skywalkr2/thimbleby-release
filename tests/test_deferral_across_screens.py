# ruff: noqa: F811
"""A put-off holds the same item off Today, Follow-ups and People alike, comes back on its day, and Undo brings it back
at once (design 6.10, 7.5; the one rule in `engine/deferral.py`). Both signals that hold an item are covered: the
Follow-ups put-off (`defer:<id>`) and Today's quiet-promise snooze (`quiet_promise:<id>`).

The People screen shows the item in the person's row of GET /api/people: `waiting_on_them` counts the promises that
person owes and is late on, and `waiting_days` is how long the longest has waited. Names, ids and days come from the
fixtures and the settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import time_machine

from tests.test_on_hold_and_follow_ups import WORKING_DAY, api, local_day, zone  # noqa: F401  (api is the fixture)
from tests.test_on_hold_and_follow_ups import _set as set_action


def _owned_by_someone_else(store, cfg):
    pm = cfg.workspace.user.person
    return next(
        a
        for a in store.read().list("action")
        if a.data["status"] == "open" and a.data.get("owners") and a.data["owners"][0]["person"] != pm
    )


def _screens(client, owner, action_id):
    """Where the action shows on each of the three screens: Today's nudge, Follow-ups' rows and later rows, and the
    count on the person's row of People."""
    lines = client.get("/api/today/queue").json()
    nudged = [a for x in lines if x["key"] == f"nudge:{owner}" for a in x["actions"]]
    sections = [s for s in client.get("/api/followups").json() if s["person"] == owner]
    rows = [a["id"] for s in sections for a in s["actions"]]
    later = [a for s in sections for a in s["later_actions"] if a["id"] == action_id]
    row = next(p for p in client.get("/api/people").json() if p["id"] == owner)
    return {
        "today": action_id in nudged,
        "waiting": action_id in rows,
        "later": later,
        "people": row["waiting_on_them"],
    }


def _on_its_day(until):
    return time_machine.travel(datetime.combine(until, WORKING_DAY.timetz()), tick=True)


def test_a_put_off_holds_a_told_action_off_all_three_screens_until_its_day_and_undo_brings_it_back(api):
    client, base, store, cfg = api
    today = local_day(datetime.now(UTC), zone(cfg))
    action = _owned_by_someone_else(store, cfg)
    owner = action.data["owners"][0]["person"]
    old = (today - timedelta(days=cfg.ui.followups.undated_after_days + 3)).isoformat()
    set_action(store, action.id, told={owner: old}, due=None)

    before = _screens(client, owner, action.id)  # (a)
    assert before["today"] and before["waiting"] and not before["later"] and before["people"] >= 1

    days = [d["days"] for s in client.get(f"{base}/followups").json() for d in s["defer_days"]]
    until = (today + timedelta(days=days[0])).isoformat()
    done = client.post(f"{base}/actions/{action.id}/defer", json={"until": until})
    assert done.status_code == 200
    held = _screens(client, owner, action.id)  # (b)
    assert not held["today"] and not held["waiting"]
    assert [(a["held_until"], a["deferral_signal"]) for a in held["later"]] == [(until, done.json()["signal"])]
    assert held["people"] == before["people"] - 1

    with _on_its_day(today + timedelta(days=days[0])):  # (c)
        back = _screens(client, owner, action.id)
    assert back["today"] and back["waiting"] and not back["later"] and back["people"] == before["people"]

    assert client.post(f"{base}/suggestions/not-now/{done.json()['signal']}/undo").status_code == 200
    undone = _screens(client, owner, action.id)  # (d)
    assert undone == before


def _quiet_screens(client, owner, action_id):
    """The same three screens for a promise gone quiet: Today's quiet-promise line, Follow-ups' rows and later rows,
    and the People count."""
    shown = _screens(client, owner, action_id)
    quiet = [x for x in client.get("/api/today/queue").json() if x["key"] == f"quiet_promise:{action_id}"]
    return {**shown, "today": bool(quiet)}, quiet


def test_a_quiet_promise_snooze_holds_the_action_off_all_three_screens_until_its_day_and_undo_brings_it_back(api):
    client, base, store, cfg = api
    pm = cfg.workspace.user.person
    action = _owned_by_someone_else(store, cfg)
    owner = action.data["owners"][0]["person"]
    set_action(store, action.id, promised_to=[pm], due=None)
    # Quiet for the setting's days, and short of the follow-up wait, so Today shows the quiet line and no nudge.
    now = WORKING_DAY + timedelta(days=cfg.steward.people.quiet_promise_days + 1)
    with time_machine.travel(now, tick=True):
        today = local_day(datetime.now(UTC), zone(cfg))
        before, quiet = _quiet_screens(client, owner, action.id)  # (a)
        assert before["today"] and before["waiting"] and not before["later"] and before["people"] >= 1
        offered = quiet[0]["snooze_days"][1]
        until = today + timedelta(days=offered["days"])
        assert offered["on"] == until.isoformat()
        done = client.post(f"{base}/quiet-promises/{action.id}/snooze", json={"until": until.isoformat()})
        assert done.status_code == 200
        signal = done.json()["signal"]
        held, _ = _quiet_screens(client, owner, action.id)  # (b)
        assert not held["today"] and not held["waiting"] and held["people"] == before["people"] - 1
        assert [(a["held_until"], a["deferral_signal"]) for a in held["later"]] == [(until.isoformat(), signal)]

    with _on_its_day(until):  # (c)
        back, _ = _quiet_screens(client, owner, action.id)
    assert back["waiting"] and not back["later"] and back["people"] == before["people"]

    with time_machine.travel(now, tick=True):
        assert client.post(f"{base}/suggestions/not-now/{signal}/undo").status_code == 200
        undone, _ = _quiet_screens(client, owner, action.id)  # (d)
        assert undone == before


def test_the_quiet_promise_key_holds_a_told_action_off_all_three_screens_until_its_day_and_undo_brings_it_back(api):
    """The other signal key on an action that was told: the snooze Today's quiet line records holds it like a
    Follow-ups put-off, because both are read by the one rule."""
    from engine import suggestions

    client, base, store, cfg = api
    today = local_day(datetime.now(UTC), zone(cfg))
    action = _owned_by_someone_else(store, cfg)
    owner = action.data["owners"][0]["person"]
    old = (today - timedelta(days=cfg.ui.followups.undated_after_days + 3)).isoformat()
    set_action(store, action.id, told={owner: old}, due=None)
    before = _screens(client, owner, action.id)  # (a)
    assert before["today"] and before["waiting"] and not before["later"] and before["people"] >= 1
    until = today + timedelta(days=cfg.steward.people.snooze_days[1])
    signal = suggestions.snooze(store, cfg, f"quiet_promise:{action.id}", [action.id], until, datetime.now(UTC))
    held = _screens(client, owner, action.id)  # (b)
    assert not held["today"] and not held["waiting"] and held["people"] == before["people"] - 1
    assert [(a["held_until"], a["deferral_signal"]) for a in held["later"]] == [(until.isoformat(), signal)]
    with _on_its_day(until):  # (c)
        back = _screens(client, owner, action.id)
    assert back["today"] and back["waiting"] and not back["later"] and back["people"] == before["people"]
    assert client.post(f"{base}/suggestions/not-now/{signal}/undo").status_code == 200
    assert _screens(client, owner, action.id) == before  # (d)


def test_only_a_signal_that_puts_an_item_off_or_takes_that_back_names_follow_ups_and_people_for_the_live_stream(api):
    from engine import deferral, suggestions
    from engine.dispatcher import signal

    client, base, store, cfg = api
    today = local_day(datetime.now(UTC), zone(cfg))
    action = _owned_by_someone_else(store, cfg)
    owner = action.data["owners"][0]["person"]
    old = (today - timedelta(days=cfg.ui.followups.undated_after_days + 3)).isoformat()
    set_action(store, action.id, told={owner: old}, due=None)

    position, _ = store.read().changed_kinds(0)
    assert signal(store, "confirmed", [action.id], now=datetime.now(UTC))
    after, kinds = store.read().changed_kinds(position)
    assert "signal" in kinds and deferral.touched_families(store, position, kinds) == []

    days = [d["days"] for s in client.get(f"{base}/followups").json() for d in s["defer_days"]]
    until = (today + timedelta(days=days[0])).isoformat()
    done = client.post(f"{base}/actions/{action.id}/defer", json={"until": until}).json()
    again, kinds = store.read().changed_kinds(after)
    assert deferral.touched_families(store, after, kinds) == ["followups", "people"]
    assert suggestions.take_back(store, done["signal"])
    _, kinds = store.read().changed_kinds(again)
    assert deferral.touched_families(store, again, kinds) == ["followups", "people"]
    assert deferral.touched_families(store, again, ["fact"]) == []
    # An Undo of the put-off removes its signal; a removed record no longer says its kind, so it still names both.
    from engine.storage.store import WriteContext

    gone, _ = store.read().changed_kinds(0)
    version = store.read().get("signal", done["signal"]).version
    with store.transaction() as tx:
        tx.delete("signal", done["signal"], WriteContext("pm", "trusted", "undo"), read_version=version)
    _, kinds = store.read().changed_kinds(gone)
    assert deferral.touched_families(store, gone, kinds) == ["followups", "people"]
