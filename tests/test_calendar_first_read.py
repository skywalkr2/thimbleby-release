"""A calendar's first entries are read by the assistant from the first day (S-2792): how far back to read mail is a
question about mail, so nothing of a calendar waits for its answer, and what an earlier version left waiting is started
at the next start."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine import acquisition, brief_coverage, source_intake
from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.watch import refresh
from tests.test_source_intake import mail
from tests.test_today_panels_jobs import MANIFEST, workspace

NOW = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
#: The entries of the made-up calendar: a meeting ahead, and one that is over two days after the first read.
AHEAD, SOON = "ev-ahead", "ev-soon"
FIXTURE = """
from pydantic import BaseModel, Field
from engine.plugin_api import EventDetails, EventPerson, MessageDetails, Poll, Settings, SourceItem


class Config(Settings):
    pass


class Items(BaseModel):
    items: list[dict] = Field(default_factory=list)


def inbox(settings, state, context):
    return Poll([SourceItem(key=e["key"], title=e["title"], text=e["text"], message=MessageDetails(**e["message"]))
                 for e in settings.items], {})


def meeting(key, day):
    return SourceItem(key=key, title="Boat trip", text="Boat trip with Ana. Bring the tickets.",
                      event=EventDetails(start=f"2026-10-{day}T14:00:00+00:00", end=f"2026-10-{day}T15:00:00+00:00",
                                         entries=True, described=True,
                                         organizer=EventPerson(address="ana@example.com", name="Ana")))


def cal(settings, state, context):
    return Poll([meeting("ev-ahead", 27), meeting("ev-soon", 20)], {})


def older(settings, since, before, limit, context):
    return []


def register(r):
    r.connector("p18/inbox", label="Inbox", settings=Items, poll=inbox, reads="mail", older=older)
    r.connector("p18/cal", label="Calendar", settings=Items, poll=cal, reads="calendar", older=older)
"""


@pytest.fixture
def account(tmp_path):
    """An account with mail and a calendar, whose add-on can read older items of both, nothing read yet."""
    ws, cfg, store = workspace(tmp_path, FIXTURE)
    store.close()
    connectors = {"p18/inbox": "mail", "p18/cal": "calendar"}
    manifest = {**MANIFEST, "provides": {"connectors": [*connectors], "connector_reads": connectors}}
    (ws.root / "plugins" / "p18" / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    items = [mail(f"m{days}", days, now=NOW) for days in (1, 2)]
    sources = [
        {"id": "m", "connector": "p18/inbox", "label": "Inbox", "account": "acc", "settings": {"items": items}},
        {"id": "c", "connector": "p18/cal", "label": "Calendar", "account": "acc", "settings": {}},
    ]
    watched = {"version": 1, "sources": sources, "sorting": "rules"}
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(watched), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def work(store, source):
    """The work one source's first read made, by its item's key: its state, and whether it was set aside."""
    view = store.read()
    found = {}
    for req in view.find("request", {"intake": source}):
        key = view.get("source", req.data["source"]).data["watched"]["key"]
        found[key] = "set aside" if req.data.get("dismissed") else req.data["state"]
    return found


def progress(store, cfg, now, source="c"):
    return next(p for p in acquisition.snapshot(store, cfg, now).sources if p.source == source)


@pytest.mark.parametrize("answer", ["before", "after", "never", "not now", "from now on"])
def test_a_calendars_first_entries_never_wait_for_how_far_back_to_read_mail(account, answer):
    ws, cfg, store = account
    reach = 0 if answer == "not now" else cfg.watch.full_read_choices[0]
    if answer == "from now on":
        source_intake.answer_full_read(ws, store, cfg, "m", 0, NOW, by="p", from_now=True)
    if answer in ("before", "not now"):
        refresh(ws, store, cfg, "m", NOW)
        source_intake.answer_full_read(ws, store, cfg, "m", reach, NOW, by="p")
    refresh(ws, store, cfg, "c", NOW)
    assert work(store, "c") == {AHEAD: "queued", SOON: "queued"}
    if answer in ("after", "never", "from now on"):
        refresh(ws, store, cfg, "m", NOW)
    if answer in ("never", "not now"):
        assert set(work(store, "m").values()) == {"needs_you"}, "mail still waits for the answer"
    if answer == "after":
        source_intake.answer_full_read(ws, store, cfg, "m", reach, NOW, by="p")
    assert work(store, "c") == {AHEAD: "queued", SOON: "queued"}
    assert progress(store, cfg, NOW).first_hold is None


def leave_waiting(store):
    """The calendar's entries as an earlier version left them: waiting for the answer about older mail."""
    ctx = WriteContext(actor="engine", trust="trusted", op="intake.take_in")
    with store.transaction() as tx:
        for req in tx.find("request", {"intake": "c"}):
            held = {
                "state": "needs_you",
                "approval": "required",
                "waiting": source_intake.WAITING,
                "awaits_reach": True,
            }
            tx.update("request", req.id, held, ctx, read_version=req.version)


def test_entries_an_earlier_version_left_waiting_start_by_themselves_once_and_one_that_is_over_does_not(account):
    ws, cfg, store = account
    refresh(ws, store, cfg, "m", NOW)
    refresh(ws, store, cfg, "c", NOW)
    leave_waiting(store)
    later = NOW + timedelta(days=2)
    refresh(ws, store, cfg, "c", later)
    assert acquisition.today_status(progress(store, cfg, later))[0] == "needs_action"
    assert source_intake.start_held_calendars(ws, store, cfg, later) == 1
    assert work(store, "c") == {AHEAD: "queued", SOON: "set aside"}
    assert set(work(store, "m").values()) == {"needs_you"}, "mail waits for its answer as before"
    before = store.read().find("request", {"intake": "c"})
    assert source_intake.start_held_calendars(ws, store, cfg, later) == 0
    assert [r.version for r in store.read().find("request", {"intake": "c"})] == [r.version for r in before]


def test_starting_the_app_starts_what_was_left_waiting(account, monkeypatch):
    from engine.worker import Events, Worker

    ws, cfg, store = account
    refresh(ws, store, cfg, "c", NOW)
    leave_waiting(store)
    worker = Worker(ws, store, cfg, Events(), on_restart=lambda: None)
    for quiet in (
        "note_running",
        "check_readers",
        "settle_acts",
        "check_switch_soon",
        "measure_soon",
        "read_catalogs_soon",
    ):
        monkeypatch.setattr(worker, quiet, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "now", lambda: NOW)
    worker._stop.set()  # the loops end at once: only what a start does first is under test
    worker.start()
    try:
        assert work(store, "c") == {AHEAD: "queued", SOON: "queued"}
    finally:
        worker.stop()


def test_an_entry_with_a_date_still_ahead_or_with_no_known_time_is_started(account):
    ws, cfg, store = account
    refresh(ws, store, cfg, "c", NOW)
    leave_waiting(store)
    ctx = WriteContext(actor="engine", trust="trusted", op="watch.entries")
    with store.transaction() as tx:
        for entry in tx.find("event", {"source": "c"}):
            tx.delete("event", entry.id, ctx, read_version=entry.version)
    assert source_intake.start_held_calendars(ws, store, cfg, NOW + timedelta(days=30)) == 2
    assert work(store, "c") == {AHEAD: "queued", SOON: "queued"}


def test_once_read_nothing_says_the_calendar_is_behind(account):
    ws, cfg, store = account
    refresh(ws, store, cfg, "c", NOW)
    ctx = WriteContext(actor="engine", trust="trusted", op="request.done")
    with store.transaction() as tx:
        for req in tx.find("request", {"intake": "c"}):
            tx.update("request", req.id, {"state": "done"}, ctx, read_version=req.version)
    found = acquisition.snapshot(store, cfg, NOW)
    assert "Calendar" not in found.standing.behind
    assert "c" not in brief_coverage.of(store, cfg, NOW).gaps
