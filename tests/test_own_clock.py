"""The moments a screen shows as they were written come in the person's own time zone, whatever zone they are kept in
(design 7.12): the last check and what it couldn't read, the reading's standing, a source's own state, the spending
limit that holds the first read, and when a service's cost report was read."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from api.own_clock import on_their_clock
from engine import acquisition, setup
from engine.config import load_config
from engine.today import zone
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

THEIR_ZONE = "America/New_York"


@pytest.fixture
def signed_in(tmp_path):
    """A workspace whose person is not in the server's zone, with one mailbox that is read and one that can't be."""
    ws = init_workspace(tmp_path / "w", template=DEMO_B, git=False)
    settings = ws.config_dir / "workspace.yaml"
    data = yaml.safe_load(settings.read_text(encoding="utf-8"))
    data.setdefault("user", {})["timezone"] = THEIR_ZONE
    settings.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    sources = [
        {"id": "a", "connector": "fake", "label": "First", "first_run": "all", "settings": {"items": []}},
        {"id": "slow", "connector": "fake", "label": "Slow", "first_run": "all", "settings": {"error": "offline"}},
    ]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")

    cfg = load_config(ws.config_dir, env={})
    base = cfg.server.base_path.rstrip("/") + "/api"

    def start() -> TestClient:
        c = TestClient(create_app(ws, cfg, "t", start_worker=False))
        c.headers["Authorization"] = "Bearer t"
        return c

    return SimpleNamespace(ws=ws, cfg=cfg, start=start, base=base, here=zone(cfg))


def written_as_theirs(text: str, here) -> bool:
    """Whether a moment is written with the offset the person's zone has at that moment."""
    at = datetime.fromisoformat(text)
    return at.utcoffset() == at.astimezone(here).utcoffset() != timedelta(0)


def test_a_check_says_the_persons_own_time_after_the_check_and_after_a_restart(signed_in):
    c = signed_in.start()
    done = c.post(f"{signed_in.base}/today/arrived/check").json()
    kept = c.get(f"{signed_in.base}/today/acquisition").json()["last_check"]
    again = signed_in.start()
    after = again.get(f"{signed_in.base}/today/acquisition").json()["last_check"]
    for text in (done["checked_at"], kept["at"], after["at"]):
        assert written_as_theirs(text, signed_in.here), text
        assert abs(datetime.now(UTC) - datetime.fromisoformat(text)) < timedelta(minutes=5)
    assert kept == after


def test_a_check_kept_in_universal_time_reads_as_the_persons_own_evening(signed_in):
    acquisition.keep_last_check(
        SimpleNamespace(path=signed_in.ws.db_path),
        acquisition.LastCheck(
            at="2026-12-26T02:37:00+00:00",
            throttled=1,
            problems=[
                acquisition.Problem(
                    "throttled", "Slow", until="2026-12-26T03:00:00+00:00", last_read="2026-12-25T20:15:00+00:00"
                )
            ],
        ),
    )
    c = signed_in.start()
    last = c.get(f"{signed_in.base}/today/acquisition").json()["last_check"]
    assert last["at"] == "2026-12-25T21:37:00-05:00"
    assert last["problems"][0]["until"] == "2026-12-25T22:00:00-05:00"
    assert last["problems"][0]["last_read"] == "2026-12-25T15:15:00-05:00"


def test_when_a_source_was_last_read_is_the_persons_own_time_on_today_in_the_header_and_on_the_source(signed_in):
    c = signed_in.start()
    c.post(f"{signed_in.base}/today/arrived/check")
    seen = c.get(f"{signed_in.base}/today/acquisition").json()
    read = [
        next(s["last_read_at"] for s in seen["sources"] if s["source"] == "a"),
        seen["standing"]["last_read_at"],
        next(s["reading"]["last_read_at"] for s in c.get(f"{signed_in.base}/watch").json() if s["id"] == "a"),
        c.get(f"{signed_in.base}/status").json()["assistant"]["reading"]["last_read_at"],
    ]
    for text in read:
        assert written_as_theirs(text, signed_in.here), text


def test_what_setup_says_of_the_first_read_and_of_a_spending_limit_is_the_persons_own_time(signed_in, monkeypatch):
    held = setup.Reading(
        "working",
        stage="limit",
        limit="day",
        limit_until="2026-12-26T00:00:00+00:00",
        until="2026-12-26T01:00:00+00:00",
        standing={"phase": "saved", "last_read_at": "2026-12-25T23:30:00+00:00"},
    )
    monkeypatch.setattr(setup, "reading", lambda *_: held)
    c = signed_in.start()
    reading = c.get(f"{signed_in.base}/setup").json()["reading"]
    assert reading["limit_until"] == "2026-12-25T19:00:00-05:00"
    assert reading["until"] == "2026-12-25T20:00:00-05:00"
    assert reading["standing"]["last_read_at"] == "2026-12-25T18:30:00-05:00"


def test_when_a_services_costs_were_read_is_the_persons_own_time(signed_in, monkeypatch):
    from engine.ai import cost_report

    name = next(iter(signed_in.cfg.ai.providers))
    monkeypatch.setattr(cost_report, "is_on", lambda _cfg, account: account == name)
    monkeypatch.setattr(cost_report, "read", lambda _s: {"accounts": {name: {"read_at": "2026-12-26T02:37:00+00:00"}}})
    monkeypatch.setattr(cost_report, "compare", lambda *_: [])
    monkeypatch.setattr(cost_report, "failing", lambda *_: [])
    c = signed_in.start()
    (account,) = c.get(f"{signed_in.base}/ai/costs").json()["accounts"]
    assert account["read_at"] == "2026-12-25T21:37:00-05:00"


def test_moving_a_moment_to_their_clock_keeps_the_instant_and_leaves_everything_else():
    from zoneinfo import ZoneInfo

    here = ZoneInfo(THEIR_ZONE)
    moved = on_their_clock(
        {
            "at": "2026-07-01T01:30:00Z",
            "held": [{"until": datetime(2026, 1, 1, 3, tzinfo=UTC), "label": "Read 2026-07-01T01:30:00Z"}],
            "day": "2026-07-01",
            "written": "2026-07-01T09:00",
            "far": "9999-12-31T00:00:00+00:00",
            "none": None,
            "count": 3,
        },
        here,
    )
    assert moved["at"] == "2026-06-30T21:30:00-04:00"
    assert moved["held"][0]["until"].isoformat() == "2025-12-31T22:00:00-05:00"
    assert moved["held"][0]["label"] == "Read 2026-07-01T01:30:00Z"
    assert (moved["day"], moved["written"], moved["none"], moved["count"]) == (
        "2026-07-01",
        "2026-07-01T09:00",
        None,
        3,
    )
    assert datetime.fromisoformat(moved["far"]) == datetime(9999, 12, 31, tzinfo=UTC)
    assert json.dumps(on_their_clock(["0001-01-01T00:00:00+00:00"], here)) == '["0001-01-01T00:00:00+00:00"]'
