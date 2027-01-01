"""The brief's evidence and coverage, by rules, with no AI call on opening it (design 6.32; S-0932, engine and API).

A brief says what its reading rests on (`acquisition.snapshot`, never a second reading of the sources), never a plain
quiet day over a source that is waiting, failing, partial or still being worked, a line's kind of statement, why a
change matters where two records say it, the day's meetings with what is open with their attendees, a summary that went
stale, and what is known and unknown on a meeting's prep. Names, ids and days come from the fixtures and settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import brief, suggestions
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)  # a Tuesday, so the morning form is the only one due
TODAY = NOW.date()
TOKEN = "test-token-value"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.brief_coverage")
_RULE = WriteContext(actor="engine", trust="untrusted", op="calendar.keep")
ZONE_UTC = {"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"}
CHECKED = NOW - timedelta(minutes=18)  # 8:42


def day(offset: int = 0) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def at(offset: int, clock: str) -> str:
    return f"{day(offset)}T{clock}:00+00:00"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> str:
        return self.now.isoformat(timespec="seconds")


def _source(source_id: str, label: str, enabled: bool = True, connector: str = "mail") -> dict:
    return {
        "id": source_id,
        "connector": connector,
        "label": label,
        "enabled": enabled,
        "first_run": "all",
        "settings": {"items": []},
    }


def _build(tmp_path, sources=None, template=None):
    ws = init_workspace(tmp_path / "ws", template=template, git=False)
    sources = (
        sources
        if sources is not None
        else [_source("mail", "Work mail"), _source("cal", "Work calendar", connector="calendar")]
    )
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": sources, "sorting": "rules"}), encoding="utf-8"
    )
    return ws, ws.config(env=ZONE_UTC)


def _env(tmp_path, template):
    ws, cfg = _build(tmp_path, template=template)
    clock = Clock()
    store = Store(ws.db_path, cfg=cfg, clock=clock)
    try:
        yield ws, cfg, store, clock
    finally:
        store.close()


@pytest.fixture
def env(tmp_path):
    """A workspace with no template: nothing in it, so a day can be quiet."""
    yield from _env(tmp_path, None)


@pytest.fixture
def env_b(tmp_path):
    """The fictional workspace with people and work, for what needs a person."""
    yield from _env(tmp_path, DEMO_B)


def make(store, kind, ctx=_TEST, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, ctx).id


def update(store, kind, record_id, ctx=_TEST, **changes) -> None:
    with store.transaction() as tx:
        found = tx.get(kind, record_id)
        tx.update(kind, record_id, changes, ctx, read_version=found.version)


def me(cfg) -> str:
    return cfg.workspace.user.person


def read(store, source, when=CHECKED, outcome="ok", **more) -> str:
    return make(store, "watch_run", _RULE, source=source, started_at=when.isoformat(), outcome=outcome, **more)


def todays_entry(store, title="Standing check-in") -> str:
    """An entry of the work calendar on today's day, which is what makes that calendar one that could change today."""
    return make(
        store, "event", _RULE, title=title, start=at(0, "16:00"), end=at(0, "16:30"), source="cal", key="k-" + title
    )


def read_all(store) -> None:
    read(store, "mail")
    read(store, "cal")
    todays_entry(store)


def built(env, form="morning", now=NOW):
    ws, cfg, store, _ = env
    return brief.build(ws, store, cfg, now, form)


def covered(found) -> dict:
    return {s.source: s for s in found.coverage.sources}


def waiting_request(store, source, state="queued", scope="first_window", **more) -> str:
    return make(
        store,
        "request",
        _RULE,
        task="notes",
        origin="input",
        state=state,
        created_at=NOW.isoformat(),
        intake=source,
        scope=scope,
        **more,
    )


# ---- coverage and the quiet claim ----------------------------------------------------------------------------------


def test_a_quiet_day_with_every_source_checked_says_what_it_is_based_on_and_when_it_was_put_together(env):
    read_all(env[2])
    found = built(env)
    assert found.quiet and found.sections == []
    assert found.coverage.state == "ready" and found.coverage.gaps == []
    assert {s.source: s.status for s in found.coverage.sources} == {"mail": "current", "cal": "current"}
    assert [s.label for s in found.coverage.sources] == ["Work mail", "Work calendar"]
    assert datetime.fromisoformat(found.coverage.checked_by) == CHECKED
    assert {datetime.fromisoformat(s.last_checked_at) for s in found.coverage.sources} == {CHECKED}
    # When it was put together is its own time, never a source's last check.
    assert datetime.fromisoformat(found.prepared_at) == NOW != CHECKED
    assert found.coverage.unprocessed == 0


def test_a_source_that_waits_keeps_the_last_usable_evidence_names_the_gap_and_is_never_quiet(env):
    _, _, store, _ = env
    read(store, "mail")
    read(store, "cal", NOW - timedelta(hours=3))
    retry = NOW + timedelta(minutes=25)
    read(store, "cal", NOW - timedelta(minutes=2), outcome="throttled", retry_at=retry.isoformat())
    make(store, "fact", text="Cancel by Friday", on=day(2), on_kind="renewal")
    todays_entry(store)
    found = built(env)
    assert [x.kind for s in found.sections for x in s.lines] == ["dated"], "the last usable evidence still shows"
    assert not found.quiet and found.coverage.state == "preparing" and found.coverage.gaps == ["cal"]
    gap = covered(found)["cal"]
    assert gap.status == "waiting" and gap.why == "check_throttled"
    assert datetime.fromisoformat(gap.until) == retry
    assert datetime.fromisoformat(gap.last_checked_at) == NOW - timedelta(hours=3)
    assert datetime.fromisoformat(found.prepared_at) == NOW, "put together now; its evidence was checked earlier"
    assert covered(found)["mail"].status == "current"
    assert datetime.fromisoformat(found.coverage.checked_by) == NOW - timedelta(hours=3)


def test_a_waiting_source_with_nothing_to_show_is_never_quiet_either(env):
    _, _, store, _ = env
    read(store, "mail")
    read(store, "cal", NOW - timedelta(hours=3))
    read(store, "cal", NOW - timedelta(minutes=2), outcome="throttled", retry_at=(NOW + timedelta(hours=1)).isoformat())
    todays_entry(store)
    found = built(env)
    assert found.sections == [] and not found.quiet and found.coverage.state == "preparing"


def test_each_way_a_relevant_source_can_fall_short_is_its_own_status(tmp_path):
    sources = [
        _source("fresh", "Fresh"),
        _source("never", "Never read"),
        _source("broken", "Broken"),
        _source("capped", "Capped"),
        _source("old", "Old"),
        _source("blocked", "Blocked"),
        _source("busy", "Busy"),
        _source("off", "Turned off", enabled=False),
    ]
    ws, cfg = _build(tmp_path, sources)
    store = Store(ws.db_path, cfg=cfg, clock=Clock())
    try:
        for source in ("fresh", "capped", "blocked", "busy"):
            read(store, source)
        read(store, "old", NOW - timedelta(days=4))
        read(store, "broken", NOW - timedelta(days=3))
        read(store, "broken", NOW - timedelta(days=2), outcome="failed", error_kind="outage", error="x")
        waiting_request(store, "capped", "failed")
        waiting_request(store, "blocked", "needs_you", waiting="Needs your go")  # the person has to act
        waiting_request(store, "busy", "queued")
        found = brief.build(ws, store, cfg, NOW, "morning")
    finally:
        store.close()
    status = {s.source: s.status for s in found.coverage.sources}
    assert status == {
        "fresh": "current",
        "never": "waiting",
        "broken": "failed",
        "capped": "partial",
        "old": "stale",
        "blocked": "needs_action",
        "busy": "processing",
    }
    assert "off" not in status, "a source that is off is left out, and never counted as covered"
    assert found.coverage.state == "preparing" and "fresh" not in found.coverage.gaps
    assert set(found.coverage.gaps) == set(status) - {"fresh"}
    assert covered(found)["never"].last_checked_at is None, "a relevant source with no good check says so"
    assert covered(found)["busy"].unprocessed == 1 and not found.quiet


def test_a_source_that_could_not_change_today_is_not_a_gap_when_held(env):
    _, _, store, _ = env
    read_all(store)
    # Older mail held for a spending limit: the latest check is good, and the older mail is not today's.
    for _ in range(3):
        waiting_request(
            store,
            "mail",
            "queued",
            scope="reach",
            cause={"kind": "budget", "period": "day", "until": (NOW + timedelta(hours=5)).isoformat()},
        )
    found = built(env)
    assert found.quiet and found.coverage.state == "ready" and found.coverage.gaps == []
    assert covered(found)["mail"].status == "current" and covered(found)["mail"].unprocessed == 0


def test_the_quiet_day_and_its_gap_a_calendar_not_yet_checked_is_a_gap_a_backfill_is_not_and_a_verified_day_is_plain(
    env,
):
    ws, cfg, store, _ = env
    # An enabled calendar whose current check has not succeeded could hold today's entries: no events yet is not
    # evidence the day is clear.
    read(store, "mail")
    waiting = built(env)
    assert [s.source for s in waiting.coverage.sources] == ["mail", "cal"]
    assert covered(waiting)["cal"].status == "waiting" and covered(waiting)["cal"].last_checked_at is None
    assert not waiting.quiet and waiting.coverage.state == "preparing" and waiting.coverage.gaps == ["cal"]
    read(store, "cal", NOW - timedelta(minutes=2), outcome="throttled", retry_at=(NOW + timedelta(hours=1)).isoformat())
    assert not built(env).quiet and built(env).coverage.gaps == ["cal"], "still no events, still not clear"
    # The same day with only older mail being taken in leaves readiness alone, once the calendar has been checked.
    read(store, "cal")
    for _ in range(3):
        waiting_request(store, "mail", "running", scope="reach")
    backfill = built(env)
    assert backfill.coverage.state == "ready" and backfill.coverage.gaps == [] and backfill.quiet
    assert covered(backfill)["mail"].unprocessed == 0
    # A day verified genuinely quiet says so plainly: no section at all, so no empty preparation and no filler.
    assert backfill.sections == [] and [s.source for s in backfill.coverage.sources] == ["mail"]


def test_an_older_item_tied_to_todays_meeting_or_commitment_is_a_gap_and_an_unlinked_one_is_not(env_b):
    ws, cfg, store, _ = env_b
    read_all(store)
    mira = person(store)
    meeting = a_meeting(store, "Design review", at(0, "16:00"), at(0, "17:00"), attendees=[{"person": mira}])
    owed = make(store, "action", text="Send the drawings", owners=[{"person": me(cfg)}], due=day(0), project="PRJ-1")
    later = a_meeting(store, "Next quarter planning", at(40, "10:00"), at(40, "11:00"))
    # Older mail still being read, linked to nothing of today's: readiness is left alone (even tied to another day).
    waiting_request(store, "mail", "queued", scope="reach")
    waiting_request(store, "mail", "running", scope="look_back", about={"kind": "event", "id": later})
    unlinked = built(env_b)
    assert unlinked.coverage.state == "ready" and covered(unlinked)["mail"].status == "current"
    assert covered(unlinked)["mail"].unprocessed == 0 and covered(unlinked)["mail"].tied_older == 0
    # An older item already read and tied by its link to today's meeting is a gap: the source is processing, counted.
    waiting_request(store, "mail", "queued", scope="reach", about={"kind": "event", "id": meeting})
    tied = built(env_b)
    assert covered(tied)["mail"].status == "processing" and covered(tied)["mail"].tied_older == 1
    assert covered(tied)["mail"].unprocessed == 1 and tied.coverage.gaps == ["mail"] and not tied.quiet
    assert tied.coverage.unprocessed == 1 and covered(tied)["mail"].last_checked_at, "its last usable evidence shows"
    # So is one tied to a commitment of today, by its record, or to the project of one.
    waiting_request(store, "mail", "queued", scope="reach", about={"kind": "action", "id": owed})
    waiting_request(store, "mail", "running", scope="reach", project="PRJ-1")
    assert covered(built(env_b))["mail"].tied_older == 3


def test_a_calendar_that_was_checked_and_holds_nothing_today_is_left_out_of_what_the_brief_rests_on(env):
    _, _, store, _ = env
    read(store, "mail")
    read(store, "cal")
    found = built(env)
    assert [s.source for s in found.coverage.sources] == ["mail"]
    assert found.quiet and found.coverage.state == "ready"


def test_a_workspace_reading_nothing_is_not_preparing_and_stays_quiet(tmp_path):
    ws, cfg = _build(tmp_path, [_source("off", "Turned off", enabled=False)])
    store = Store(ws.db_path, cfg=cfg, clock=Clock())
    try:
        found = brief.build(ws, store, cfg, NOW, "morning")
    finally:
        store.close()
    assert found.coverage.state == "none" and found.coverage.sources == [] and found.coverage.checked_by is None
    assert found.quiet


def test_relevant_items_read_but_not_yet_processed_keep_the_brief_from_a_quiet_claim_and_say_how_many(env):
    _, _, store, _ = env
    read_all(store)
    assert built(env).quiet
    for _ in range(3):
        waiting_request(store, "mail", "queued")
    waiting_request(store, "cal", "running")
    # Mail that arrived from now on, still waiting for the assistant, is counted with them.
    make(store, "request", _RULE, task="notes", origin="input", state="queued", created_at=NOW.isoformat())
    found = built(env)
    assert not found.quiet and found.coverage.state == "preparing"
    assert covered(found)["mail"].unprocessed == 3 and covered(found)["cal"].unprocessed == 1
    assert (found.coverage.unprocessed, found.coverage.new_unprocessed) == (5, 1)
    assert set(found.coverage.gaps) == {"mail", "cal"}
    assert covered(found)["mail"].last_checked_at, "the last usable evidence keeps its own check time"


def test_the_evening_wrap_up_and_the_monday_briefing_carry_the_same_coverage(env):
    _, _, store, _ = env
    read(store, "mail")
    read(store, "cal", NOW - timedelta(minutes=2), outcome="throttled", retry_at=(NOW + timedelta(hours=1)).isoformat())
    todays_entry(store)
    evening = datetime(2026, 10, 20, 18, 0, tzinfo=UTC)
    quiet_evening = built(env, "evening", evening)
    assert not quiet_evening.quiet and quiet_evening.coverage.gaps == ["cal"]
    assert built(env, "monday").coverage.gaps == ["cal"]


# ---- prepared at, and a revision ----------------------------------------------------------------------------------


def test_the_revision_is_the_same_until_the_content_or_the_coverage_changes(env):
    ws, cfg, store, _ = env
    read_all(store)
    first, again = built(env), built(env)
    assert first.revision and first.revision == again.revision
    later = built(env, now=NOW + timedelta(minutes=3))
    assert later.revision == first.revision, "putting it together again later changes nothing the person reads"
    assert datetime.fromisoformat(later.prepared_at) == NOW + timedelta(minutes=3)
    make(store, "fact", text="Cancel by Friday", on=day(2), on_kind="renewal")
    changed = built(env)
    assert changed.revision != first.revision, "new content"
    read(store, "mail", NOW - timedelta(minutes=1))
    after_check = built(env)
    assert after_check.revision != changed.revision, "a newer check changes what the brief rests on"
    assert {s.source: s.last_checked_at for s in after_check.coverage.sources}["mail"].startswith("2026-10-20T08:59")


# ---- the replays ---------------------------------------------------------------------------------------------------


def test_a_delayed_source_recovers_the_gap_goes_the_revision_changes_and_its_change_appears_once(env):
    ws, cfg, store, clock = env
    read(store, "mail")
    read(store, "cal", NOW - timedelta(hours=3))
    read(
        store,
        "cal",
        NOW - timedelta(minutes=2),
        outcome="throttled",
        retry_at=(NOW + timedelta(minutes=25)).isoformat(),
    )
    todays_entry(store)
    held = built(env)
    assert held.coverage.state == "preparing" and not held.quiet
    assert not [x for s in held.sections for x in s.lines if x.kind == "invitation"]

    # The calendar answers: a meeting the person is asked to arrives, once.
    clock.now = NOW - timedelta(hours=1)
    meeting = make(
        store,
        "event",
        _RULE,
        title="Client review",
        start=at(0, "15:00"),
        end=at(0, "16:00"),
        invitation=True,
        organizer={"address": "organizer@example.com", "name": "Quinn Fictional"},
        source="cal",
        key="key-review",
    )
    clock.now = NOW
    read(store, "cal", NOW - timedelta(minutes=1))
    recovered = built(env)
    assert recovered.revision != held.revision
    assert recovered.coverage.state == "ready" and recovered.coverage.gaps == []
    invitations = [x for s in recovered.sections for x in s.lines if x.kind == "invitation"]
    assert [(x.change, x.link) for x in invitations] == [("new", ("event", meeting))]
    again = built(env)
    assert again.revision == recovered.revision
    assert [e.data["title"] for e in store.read().list("event")].count("Client review") == 1


def test_a_background_arrival_changes_the_brief_but_building_it_writes_nothing(env):
    ws, cfg, store, _ = env
    read_all(store)
    before = built(env)
    seq = lambda: len(store.read().ledger())  # noqa: E731
    marks = lambda: [r.data for r in store.read().list("screen_look")]  # noqa: E731
    written, looks = seq(), marks()
    for _ in range(3):
        built(env)
    assert (seq(), marks()) == (written, looks), "reading the brief writes nothing the person could be editing"
    make(store, "fact", text="Cancel by Friday", on=day(2), on_kind="renewal")
    after = built(env)
    assert after.revision != before.revision and after.sections and not before.sections
    assert (before.form, before.day, before.coverage) == (after.form, after.day, after.coverage)


# ---- the kind of statement every line is ---------------------------------------------------------------------------


def a_meeting(store, title, start, end, **more) -> str:
    return make(store, "event", trust="trusted", title=title, start=start, end=end, **more)


def person(store, name="Mira Fictional") -> str:
    return make(store, "person", full_name=name)


def lines_of(found) -> list[brief.Line]:
    return [x for s in found.sections for x in s.lines]


def test_every_line_says_what_kind_of_statement_it_is(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    mira = person(store)
    a_meeting(store, "Call with the printer", at(1, "10:00"), at(1, "11:00"))
    a_meeting(store, "Dentist", at(1, "10:30"), at(1, "11:30"))
    make(store, "fact", text="Cancel by Friday", on=day(2), on_kind="renewal")
    due = make(store, "action", text="Send the estimate", owners=[{"person": me(cfg)}], due=day(0), promised_to=[mira])
    # Its line on Today was put off, so the brief lists it.
    suggestions.snooze(store, cfg, f"todo_now:{due}", [due], clock.now.date() + timedelta(days=1), clock.now)
    make(store, "action", text="Renew the pass", owners=[{"person": me(cfg)}], due=day(2))
    found = built(env_b)
    kinds = {x.kind: x.statement for x in lines_of(found)}
    assert kinds["own_due"] == "confirmed" and kinds["dated"] == "confirmed"
    assert all(brief.STATEMENT_OF[k] == v for k, v in kinds.items())
    assert kinds["yes"] == "proposed", "a reminder offered waits for the person"
    assert all(x.statement in brief.STATEMENTS for x in lines_of(found))


def test_the_kinds_of_line_each_have_a_statement_and_what_is_done_is_applied_work(env):
    # A new kind of line cannot be added without saying what kind of statement it is.
    emitted = {
        "invitation", "fact", "requested_action", "clash", "standup", "capacity", "dated", "meeting_wait", "own_due",
        "owed_late", "yes", "digest", "on_today", "days_off", "done", "moved_ahead", "carried",
        "carried_late", "waiting", "waiting_answer", "closed", "moved", "news", "prepare", "commitment", "consequence",
    }  # fmt: skip
    assert emitted <= set(brief.STATEMENT_OF) | {"yes", "digest"}
    assert brief.STATEMENT_OF["done"] == "done"
    assert brief.statement_of(brief.Line("k", "yes", change="reminder_offer")) == "proposed"
    assert brief.statement_of(brief.Line("k", "yes", change="decision")) == "proposed"
    assert brief.statement_of(brief.Line("k", "digest")) == "proposed"


def test_a_done_line_in_the_evening_is_applied_work_with_its_receipt(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    done = make(store, "action", text="Send the estimate", owners=[{"person": me(cfg)}], status="open")
    clock.now = datetime(2026, 10, 20, 17, 0, tzinfo=UTC)
    update(store, "action", done, status="done")
    found = built(env_b, "evening", datetime(2026, 10, 20, 18, 0, tzinfo=UTC))
    (line,) = [x for x in lines_of(found) if x.kind == "done"]
    assert (line.statement, line.link) == ("done", ("action", done))


# ---- why it matters, and what needs preparation ------------------------------------------------------------------


def an_invitation(store, clock, when, title, start, end, **more) -> str:
    clock.now = when
    return make(
        store,
        "event",
        _RULE,
        title=title,
        start=start,
        end=end,
        invitation=True,
        organizer={"address": "organizer@example.com", "name": "Quinn Fictional"},
        source="cal",
        **more,
    )


def an_invitation_from(store, clock, when, quote, title, start, end, **more) -> str:
    """An invitation the calendar brought in, made from these exact words of a source."""
    clock.now = when
    return make(
        store,
        "event",
        heard(quote, _RULE),
        title=title,
        start=start,
        end=end,
        invitation=True,
        organizer={"address": "organizer@example.com", "name": "Quinn Fictional"},
        source="cal",
        **more,
    )


def changed_line(found, event) -> brief.Line:
    return next(x for x in lines_of(found) if x.kind == "invitation" and x.link == ("event", event))


def test_a_moved_meeting_that_now_clashes_says_so_and_names_the_other_meeting(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    a_meeting(store, "Dentist", at(1, "10:00"), at(1, "11:00"))
    moved = an_invitation(store, clock, NOW - timedelta(days=3), "Print call", at(1, "14:00"), at(1, "15:00"))
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", moved, _RULE, start=at(1, "10:30"), end=at(1, "11:30"))
    clock.now = NOW
    line = changed_line(built(env_b), moved)
    assert line.change == "moved" and line.statement == "confirmed"
    (why,) = line.related
    assert (why.kind, why.change, why.statement, why.other) == ("consequence", "clash_made", "consequence", "Dentist")


def test_a_moved_meeting_that_no_longer_clashes_says_the_clash_is_gone(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    a_meeting(store, "Dentist", at(1, "10:00"), at(1, "11:00"))
    moved = an_invitation(store, clock, NOW - timedelta(days=3), "Print call", at(1, "10:30"), at(1, "11:30"))
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", moved, _RULE, start=at(1, "14:00"), end=at(1, "15:00"))
    clock.now = NOW
    (why,) = changed_line(built(env_b), moved).related
    assert (why.change, why.other) == ("clash_cleared", "Dentist")


def test_a_moved_meeting_with_no_clash_before_or_after_gets_no_invented_consequence(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    moved = an_invitation(store, clock, NOW - timedelta(days=3), "Print call", at(1, "10:30"), at(1, "11:30"))
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", moved, _RULE, start=at(1, "14:00"), end=at(1, "15:00"))
    clock.now = NOW
    assert changed_line(built(env_b), moved).related == []


def test_a_moved_date_that_passes_a_commitment_waiting_on_it_says_which(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    mira = person(store)
    meeting = an_invitation(store, clock, NOW - timedelta(days=3), "Print review", at(1, "10:00"), at(1, "11:00"))
    upstream = make(
        store,
        "action",
        text="Approve the proofs",
        owners=[{"person": mira}],
        promised_to=[me(cfg)],
        due=day(1),
        due_event=meeting,
    )
    waits = make(
        store,
        "action",
        text="Send the print order",
        owners=[{"person": me(cfg)}],
        due=day(2),
        on_hold={"waiting_for": "the proofs", "since": day(-1), "on": upstream},
    )
    unrelated = make(store, "action", text="Book the room", owners=[{"person": me(cfg)}], due=day(2))
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", meeting, _RULE, start=at(5, "10:00"), end=at(5, "11:00"))
    update(store, "action", upstream, _RULE, due=day(5))
    clock.now = NOW
    found = built(env_b)
    moved = [x for x in lines_of(found) if x.link in (("action", upstream), ("event", meeting))]
    passes = [r for x in moved for r in x.related if r.change == "passes"]
    assert passes and {r.link for r in passes} == {("action", waits)}
    assert unrelated and all(r.link != ("action", unrelated) for x in moved for r in x.related)
    assert (passes[0].text, passes[0].day) == ("Send the print order", day(2))


def test_the_days_meetings_list_what_is_open_with_their_attendees_each_linking_its_prep(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    mira, noor = person(store), person(store, "Noor Fictional")
    review = a_meeting(
        store,
        "Design review",
        at(0, "14:00"),
        at(0, "15:00"),
        attendees=[{"person": mira, "response": "accepted"}],
    )
    solo = a_meeting(store, "Focus block", at(0, "16:00"), at(0, "17:00"))
    quiet = a_meeting(
        store, "Catch-up", at(0, "12:00"), at(0, "12:30"), attendees=[{"person": noor, "response": "accepted"}]
    )
    owed = make(store, "action", text="Send the drawings", owners=[{"person": me(cfg)}], promised_to=[mira], due=day(0))
    later = make(store, "action", text="Share the budget", owners=[{"person": me(cfg)}], promised_to=[mira], due=day(3))
    theirs = make(store, "action", text="Return the proofs", owners=[{"person": mira}], promised_to=[me(cfg)])
    found = built(env_b)
    (section,) = [s for s in found.sections if s.key == "prepare"]
    (line,) = section.lines
    assert (line.kind, line.link, line.at, line.text, line.statement) == (
        "prepare",
        ("event", review),
        "14:00",
        "Design review",
        "consequence",
    )
    assert solo and quiet, "a meeting with nothing open with its attendees has no line"
    commitments = {r.link[1]: r for r in line.related}
    assert set(commitments) == {owed, later, theirs}
    assert commitments[owed].state == "due_before" and commitments[later].state is None
    assert (commitments[owed].change, commitments[theirs].change) == ("promised_to", "promised_by")
    assert all(r.statement == "confirmed" for r in line.related)
    assert [s.key for s in found.sections].index("prepare") < len(found.sections)


# ---- a current claim that linked evidence calls into question (A13) ----------------------------------------------


def project(store, summary, **more) -> str:
    return make(store, "project", name=more.pop("name", "Harbor onboarding"), summary=summary, **more)


def heard(quote, ctx=_TEST, source="note") -> WriteContext:
    """A write grounded on these exact words of a source, as an applied change carries them into the ledger."""
    return WriteContext(actor=ctx.actor, trust=ctx.trust, op=ctx.op, evidence={"source": source, "quote": quote})


def doubts(found) -> list[brief.Line]:
    return [x for x in lines_of(found) if x.kind == "doubted_claim"]


def test_a_plan_a_linked_moved_date_contradicts_is_flagged_with_the_claim_and_the_evidence(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    plan = f"The onboarding session is on {claimed.isoformat()}."
    owner = project(store, plan, ctx=heard(plan))
    # The meeting was made from the very words the summary rests on, and they name it by itself: the evidence connects
    # the claim to this meeting.
    session = a_meeting(store, "Onboarding session", at(5, "10:00"), at(5, "11:00"), project=owner, ctx=heard(plan))
    clock.now = NOW - timedelta(days=2)
    update(store, "event", session, start=at(12, "10:00"), end=at(12, "11:00"))
    clock.now = NOW
    (line,) = doubts(built(env_b))
    assert (line.link, line.statement, line.change, line.day) == (
        ("project", owner),
        "confirmed",
        "moved",
        claimed.isoformat(),
    )
    assert "onboarding session" in line.detail
    (why,) = line.related
    assert (why.kind, why.link, why.day, why.text, why.statement) == (
        "evidence",
        ("event", session),
        day(12),
        "Onboarding session",
        "confirmed",
    )
    assert datetime.fromisoformat(why.when) == NOW - timedelta(days=2)
    assert [s.key for s in built(env_b).sections if line.key in {x.key for x in s.lines}] == ["risk"]


def test_a_day_written_without_its_year_is_read_from_the_day_the_summary_was_written(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    plan = f"Prepare the harbor badges by {claimed.strftime('%b')} {claimed.day}"
    owner = project(store, plan, ctx=heard(plan))
    task = make(
        store,
        "action",
        heard(plan),
        text="Prepare the harbor badges",
        owners=[{"person": me(cfg)}],
        due=claimed.isoformat(),
        project=owner,
    )
    clock.now = NOW - timedelta(days=1)
    update(store, "action", task, due=day(9))
    clock.now = NOW
    (line,) = doubts(built(env_b))
    assert (line.link, line.change, line.day, line.related[0].link) == (
        ("project", owner),
        "moved",
        claimed.isoformat(),
        ("action", task),
    )


@pytest.mark.parametrize("reason", ["cancelled", "closed_differently", "newer_fact"])
def test_each_kind_of_linked_evidence_can_call_a_plan_into_question(env_b, reason):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    plan = f"Handover is planned for {claimed.isoformat()}."
    owner = project(store, plan, ctx=heard(plan))
    clock.now = NOW - timedelta(days=2)
    if reason == "cancelled":
        entry = a_meeting(store, "Handover", at(5, "10:00"), at(5, "11:00"), project=owner, ctx=heard(plan))
        update(store, "event", entry, cancelled=True)
    elif reason == "closed_differently":
        task = make(
            store,
            "action",
            heard(plan),
            text="Handover",
            owners=[{"person": me(cfg)}],
            due=claimed.isoformat(),
            project=owner,
        )
        update(store, "action", task, status="dropped")
    elif reason == "newer_fact":
        # The fact made from the summary's own words later says another day.
        fact = make(store, "fact", heard(plan), text=plan, on=claimed.isoformat(), on_kind="deadline", project=owner)
        clock.now = NOW - timedelta(days=1)
        update(store, "fact", fact, on=day(12))
    clock.now = NOW
    (line,) = doubts(built(env_b))
    expected = "moved" if reason == "cancelled" else reason
    assert line.change == expected and line.related[0].change == expected and line.link == ("project", owner)


def test_an_unrelated_change_on_the_same_project_and_date_is_reported_alone_beside_the_one_the_evidence_connects(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    plan = f"The onboarding session is on {claimed.isoformat()}."
    owner = project(store, plan, ctx=heard(plan))
    # Same project, same day, no shared evidence: a meeting the calendar brought in.
    unrelated = an_invitation(
        store, clock, NOW - timedelta(days=10), "Supplier visit", at(5, "09:00"), at(5, "09:30"), project=owner
    )
    # Same project, same day, made from the summary's own words.
    linked = an_invitation_from(
        store,
        clock,
        NOW - timedelta(days=10),
        plan,
        "Onboarding session",
        at(5, "14:00"),
        at(5, "15:00"),
        project=owner,
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", unrelated, _RULE, start=at(6, "09:00"), end=at(6, "09:30"))
    update(store, "event", linked, _RULE, start=at(7, "14:00"), end=at(7, "15:00"))
    clock.now = NOW
    found = built(env_b)
    (line,) = doubts(found)
    assert line.related[0].link == ("event", linked), (
        "only the change the evidence connects calls the claim into question"
    )
    # Both changes are reported on their own as what changed.
    assert changed_line(found, unrelated).change == "moved"
    assert changed_line(found, linked).change == "moved"


def test_an_unrelated_change_on_the_same_project_and_date_leaves_the_claim_unverified(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    plan = f"Harbor team is available for onboarding on {claimed.isoformat()}."
    owner = project(store, plan, ctx=heard(plan))
    unrelated = an_invitation(
        store, clock, NOW - timedelta(days=10), "Supplier visit", at(5, "09:00"), at(5, "09:30"), project=owner
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", unrelated, _RULE, start=at(6, "09:00"), end=at(6, "09:30"))
    clock.now = NOW
    found = built(env_b)
    assert doubts(found) == [], "a shared project and date connect nothing"
    assert changed_line(found, unrelated).change == "moved", "the verified change still appears on its own"


@pytest.mark.parametrize(
    "words",
    [
        "Onboarding is on {day} and the handover is on {day}.",
        "Onboarding and the handover are both on {day}.",
    ],
    ids=["two_mentions", "one_shared_date"],
)
@pytest.mark.parametrize(
    "own_words",
    [None, ["alongside"]],
    ids=["shipped_words", "own_words_without_and_or_both"],
)
def test_one_paragraph_covering_two_plans_leaves_the_claim_unverified_and_the_change_appears_alone(
    env_b, words, own_words
):
    ws, cfg, store, clock = env_b
    # A workspace's own list adds to the shipped ambiguity words: one that leaves out "and" and "both" keeps them.
    cfg.language.plan_joiner_words = own_words
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    # Two plans on the same day, named twice or under one shared date: the date can't tell them apart, and nothing says
    # which one this meeting is.
    planned = TODAY + timedelta(days=5)
    paragraph = words.format(day=planned.isoformat())
    owner = project(store, paragraph, ctx=heard(paragraph))
    # Both cite the same paragraph, which names two plans: nothing says which plan this meeting is.
    session = an_invitation_from(
        store, clock, NOW - timedelta(days=10), paragraph, "Session", at(5, "14:00"), at(5, "15:00"), project=owner
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", session, _RULE, start=at(7, "14:00"), end=at(7, "15:00"))
    clock.now = NOW
    found = built(env_b)
    assert doubts(found) == []
    assert changed_line(found, session).change == "moved"


@pytest.mark.parametrize("own_words", [None, ["alongside"]], ids=["shipped_words", "own_word_added"])
def test_a_sentence_joining_two_plans_by_a_word_the_filter_lacks_still_leaves_the_claim_unverified(env_b, own_words):
    ws, cfg, store, clock = env_b
    cfg.language.plan_joiner_words = own_words
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    planned = TODAY + timedelta(days=5)
    # One plan mention, joined to a second plan by a word the shipped filter doesn't hold. The words never name this
    # meeting by itself, so nothing positively identifies which plan it is.
    sentence = f"Onboarding runs alongside the handover on {planned.isoformat()}."
    owner = project(store, sentence, ctx=heard(sentence))
    session = an_invitation_from(
        store, clock, NOW - timedelta(days=10), sentence, "Session", at(5, "14:00"), at(5, "15:00"), project=owner
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", session, _RULE, start=at(7, "14:00"), end=at(7, "15:00"))
    clock.now = NOW
    found = built(env_b)
    assert doubts(found) == [], "with or without the own word, the claim stays unverified"
    assert changed_line(found, session).change == "moved"


def test_a_missed_target_is_not_evidence_against_a_claim_even_on_the_same_date(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    # The summary plans an unrelated day, and another summary names the very day of the missed target: no record says
    # either claim is about the target, so neither is flagged.
    other = project(store, f"Handover is planned for {day(5)}.", target=day(-3), name="Other day")
    same = project(store, f"Handover is planned for {day(-3)}.", target=day(-3), name="Same day")
    clock.now = NOW
    assert doubts(built(env_b)) == []
    assert other and same


def test_a_settled_fact_naming_a_past_date_is_never_flagged_and_a_claim_no_evidence_decides_is_left_alone(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    settled = project(store, f"Launched on {day(-30)}; onboarding is next.", name="Settled")
    undecided = project(store, f"Onboarding is set for {day(5)}.", name="Undecided")
    other = project(store, "Another project", name="Other")
    # Moves and facts that are not linked to the project, or are about another day, decide nothing.
    session = a_meeting(store, "Elsewhere", at(5, "10:00"), at(5, "11:00"), project=other)
    clock.now = NOW - timedelta(days=2)
    update(store, "event", session, start=at(12, "10:00"), end=at(12, "11:00"))
    unrelated = a_meeting(store, "Unrelated", at(7, "10:00"), at(7, "11:00"), project=undecided)
    update(store, "event", unrelated, start=at(8, "10:00"), end=at(8, "11:00"))
    clock.now = NOW
    # A past date in the settled summary, even with linked records that moved, is history.
    moved_past = a_meeting(store, "Launch party", at(-30, "10:00"), at(-30, "11:00"), project=settled)
    clock.now = NOW - timedelta(days=1)
    update(store, "event", moved_past, start=at(-29, "10:00"), end=at(-29, "11:00"))
    clock.now = NOW
    assert doubts(built(env_b)) == []


def test_nothing_is_flagged_because_time_passed_and_a_log_entry_decides_nothing(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=200)
    made = project(store, f"Onboarding is set for {day(5)}. Design is 60% done.")
    clock.now = NOW - timedelta(days=1)
    update(store, "project", made, log=[{"on": clock.now.date().isoformat(), "text": "Met the printer"}])
    clock.now = NOW
    assert doubts(built(env_b)) == []


def test_a_finished_project_is_not_flagged_and_there_is_no_age_setting(env_b):
    ws, cfg, store, clock = env_b
    from engine.config.schema import BriefSettings

    assert not [name for name in BriefSettings.model_fields if "stale" in name or "summary" in name]
    read_all(store)
    clock.now = NOW - timedelta(days=20)
    claimed = TODAY + timedelta(days=5)
    done = project(store, f"Onboarding on {claimed.isoformat()}.", status="Done")
    session = a_meeting(store, "Onboarding session", at(5, "10:00"), at(5, "11:00"), project=done)
    clock.now = NOW - timedelta(days=2)
    update(store, "event", session, start=at(12, "10:00"), end=at(12, "11:00"))
    clock.now = NOW
    assert doubts(built(env_b)) == []


def test_a_mixed_summary_calls_into_question_only_the_line_its_evidence_connects_and_leaves_the_rest_as_written(env_b):
    """One long-lived summary, written long ago, with four lines (S-1041, A13): a plan whose own evidence moved, a plan
    only an unrelated meeting on its project moved, an undated settled line and a settled line with a past day. Each is
    judged by its own evidence and dates; the age of the summary decides nothing."""
    ws, cfg, store, clock = env_b
    read_all(store)
    clock.now = NOW - timedelta(days=200)
    linked_day, other_day, past_day = TODAY + timedelta(days=4), TODAY + timedelta(days=5), TODAY - timedelta(days=150)
    linked = f"The onboarding session is on {linked_day.isoformat()}."
    other = f"The supplier visit is on {other_day.isoformat()}."
    undated = "The printer is chosen."
    settled = f"Design was signed off on {past_day.isoformat()}."
    summary = " ".join((linked, other, undated, settled))
    owner = project(store, summary, ctx=heard(summary))
    session = a_meeting(store, "Onboarding session", at(4, "10:00"), at(4, "11:00"), project=owner, ctx=heard(linked))
    visit = an_invitation(
        store, clock, NOW - timedelta(days=10), "Supplier visit", at(5, "09:00"), at(5, "09:30"), project=owner
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", session, start=at(12, "10:00"), end=at(12, "11:00"))
    clock.now = NOW
    # After the linked move alone, the plan's line is already stale: this is the state the unrelated update must leave.
    (stale,) = doubts(built(env_b))
    assert (stale.link, stale.change, stale.day) == (("project", owner), "moved", linked_day.isoformat())
    clock.now = NOW - timedelta(hours=1)
    update(store, "event", visit, _RULE, start=at(6, "09:00"), end=at(6, "09:30"))
    clock.now = NOW
    found = built(env_b)
    (line,) = doubts(found)
    assert (line.link, line.change, line.day) == (("project", owner), "moved", linked_day.isoformat())
    assert (line.text, line.detail, line.related) == (stale.text, stale.detail, stale.related), (
        "the same line still points to the same stale evidence after the unrelated update"
    )
    assert line.related[0].link == ("event", session), (
        "the plan the evidence connects is the only one called into question"
    )
    assert changed_line(found, visit).change == "moved", "the unrelated plan's change appears on its own, verified"
    flagged = " ".join(filter(None, (line.text, line.detail, line.day)))
    for left_alone in (other_day.isoformat(), undated, past_day.isoformat()):
        assert left_alone not in flagged, f"{left_alone!r} is left as written"
    from engine.config.schema import BriefSettings

    assert not [name for name in BriefSettings.model_fields if "stale" in name or "summary" in name]


# ---- meeting prep: what is known and what is not -------------------------------------------------------------------


def prep_of(env, event, now=NOW):
    from engine import meeting_prep

    _, cfg, store, _ = env
    return meeting_prep.prep(store, cfg, event, now)


def test_a_prep_tells_the_time_as_last_checked_from_a_suggestion_and_says_what_it_does_not_know(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    mira = person(store)
    event = a_meeting(
        store,
        "Design review",
        at(0, "14:00"),
        at(0, "15:00"),
        attendees=[{"person": mira, "response": "accepted"}, {"name": "Guest", "address": "g@example.com"}],
        source="cal",
        key="design",
    )
    found = prep_of(env_b, event)
    assert datetime.fromisoformat(found.known.checked_at) == CHECKED
    assert (found.known.source, found.known.source_status) == ("Work calendar", "current")
    assert found.known.time == "checked"
    assert found.known.agenda == "unknown" and found.known.availability == "unknown"


def test_a_prep_for_a_source_that_is_waiting_does_not_present_the_time_as_checked_now(env_b):
    ws, cfg, store, clock = env_b
    read(store, "mail")
    read(store, "cal", NOW - timedelta(hours=3))
    read(store, "cal", NOW - timedelta(minutes=2), outcome="throttled", retry_at=(NOW + timedelta(hours=1)).isoformat())
    event = a_meeting(
        store, "Design review", at(0, "14:00"), at(0, "15:00"), attendees=[{"person": person(store)}], source="cal"
    )
    found = prep_of(env_b, event)
    assert found.known.source_status == "waiting"
    assert datetime.fromisoformat(found.known.checked_at) == NOW - timedelta(hours=3)


def test_a_meeting_the_person_added_is_their_own_time_and_one_with_nobody_else_has_no_availability_to_know(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    event = a_meeting(store, "Focus block", at(0, "16:00"), at(0, "17:00"), role="attend")
    found = prep_of(env_b, event)
    assert (found.known.time, found.known.checked_at, found.known.availability) == ("yours", None, "nobody")
    assert found.known.agenda == "unknown"


def test_when_the_meeting_moves_the_prep_follows_the_same_entry_keeps_its_links_and_notes_and_drops_the_old_time(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    mira = person(store)
    owed = make(store, "action", text="Send the drawings", owners=[{"person": me(cfg)}], promised_to=[mira], due=day(1))
    event = an_invitation(
        store,
        clock,
        NOW - timedelta(days=3),
        "Design review",
        at(1, "14:00"),
        at(1, "15:00"),
        attendees=[{"person": mira, "response": "accepted"}],
    )
    from engine import meeting_prep

    note = meeting_prep.ask_for_note(store, event, "Keep it short")
    before = prep_of(env_b, event)
    clock.now = NOW - timedelta(hours=2)
    update(store, "event", event, _RULE, start=at(3, "09:00"), end=at(3, "10:00"))
    clock.now = NOW
    after = prep_of(env_b, event)
    assert after.event == before.event == event, "the same entry, never a second one"
    assert after.start == at(3, "09:00") and after.start != before.start
    assert (
        [i.id for p in after.people for i in p.promised_to]
        == [owed]
        == [i.id for p in before.people for i in p.promised_to]
    )
    assert meeting_prep.note_state(store.read(), event).request == note, "the person's own note is kept"
    assert len([e for e in store.read().list("event") if e.data["title"] == "Design review"]) == 1


# ---- opening makes no AI call --------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    ws, cfg = _build(tmp_path, template=DEMO_B)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        yield http, app.state.store, ws


def test_opening_and_reopening_the_brief_and_a_meeting_prep_calls_no_provider_and_makes_no_request(client, monkeypatch):
    http, store, ws = client
    from engine.ai import router

    def refused(*_a, **_k):
        raise AssertionError("opening a view called the provider layer")

    monkeypatch.setattr(router.Router, "call", refused)
    read_all(store)
    mira = person(store)
    event = a_meeting(
        store, "Design review", at(0, "14:00"), at(0, "15:00"), attendees=[{"person": mira, "response": "accepted"}]
    )
    make(store, "action", text="Send the drawings", owners=[{"person": me(ws.config(env={}))}], promised_to=[mira])
    requests_before = len(store.read().list("request"))
    runs_before = len(store.read().list("run")) if store.read().has("run") else 0
    ledger_before = len(store.read().ledger())
    for _ in range(2):
        for form in (None, "morning", "evening", "monday"):
            got = http.get("/api/brief", params={"form": form} if form else {})
            assert got.status_code == 200, got.text
        got = http.get(f"/api/meetings/{event}/prep")
        assert got.status_code == 200, got.text
    assert len(store.read().list("request")) == requests_before
    assert (len(store.read().list("run")) if store.read().has("run") else 0) == runs_before
    assert len(store.read().ledger()) == ledger_before, "opening writes nothing"


def test_the_brief_view_carries_coverage_revision_prepared_at_and_each_lines_statement(client):
    http, store, ws = client
    now = datetime.now(UTC)  # the route reads the app's own clock
    read(store, "mail", now - timedelta(minutes=20))
    read(store, "cal", now - timedelta(hours=3))
    read(store, "cal", now - timedelta(minutes=2), outcome="throttled", retry_at=(now + timedelta(hours=1)).isoformat())
    make(
        store,
        "event",
        _RULE,
        title="Standing check-in",
        start=(now + timedelta(minutes=1)).isoformat(),
        end=(now + timedelta(minutes=2)).isoformat(),
        source="cal",
        key="k-today",
    )
    make(store, "fact", text="Cancel by Friday", on=(now.date() + timedelta(days=1)).isoformat(), on_kind="renewal")
    body = http.get("/api/brief", params={"form": "morning"}).json()
    assert body["coverage"]["state"] == "preparing" and body["coverage"]["gaps"] == ["cal"]
    gap = next(s for s in body["coverage"]["sources"] if s["source"] == "cal")
    assert (gap["status"], gap["label"], gap["why"]) == ("waiting", "Work calendar", "check_throttled")
    assert gap["until"] and gap["last_checked_at"] and body["revision"] and body["prepared_at"]
    assert body["prepared_at"] != gap["last_checked_at"]
    assert not body["quiet"]
    lines = [x for s in body["sections"] for x in s["lines"]]
    assert lines and {x["statement"] for x in lines} <= {"confirmed", "consequence", "proposed", "done"}
    again = http.get("/api/brief", params={"form": "morning"}).json()
    assert again["revision"] == body["revision"]


def test_the_meeting_prep_view_carries_what_is_known(client):
    http, store, ws = client
    read_all(store)
    event = a_meeting(
        store,
        "Design review",
        at(0, "14:00"),
        at(0, "15:00"),
        attendees=[{"person": person(store), "response": "accepted"}],
        source="cal",
        key="design",
    )
    body = http.get(f"/api/meetings/{event}/prep").json()
    assert body["known"]["time"] == "checked" and body["known"]["source"] == "Work calendar"
    assert (body["known"]["agenda"], body["known"]["availability"]) == ("unknown", "known")


# ---- a detail read in a mail --------------------------------------------------------------------------------------


def a_detail(store, clock, text, **more) -> str:
    """A detail the assistant recorded from an outside mail an hour before the brief."""
    clock.now = NOW - timedelta(hours=1)
    made = make(
        store, "fact", _RULE, text=text, trust="untrusted", evidence={"source": "note", "quote": text.lower()}, **more
    )
    clock.now = NOW
    return made


def changed_lines(found) -> list[brief.Line]:
    return next((s.lines for s in found.sections if s.key == "changed"), [])


def test_a_detail_from_an_outside_mail_is_told_only_when_it_touches_something_open_of_the_persons(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    a_detail(store, clock, "Profiles like yours list a figure of 40")
    assert changed_lines(built(env_b)) == [], "a figure on a profile touches nothing of theirs"
    with store.transaction() as tx:
        plan = tx.create("project", {"name": "The garden shed"}, _TEST).id
    shed = a_detail(store, clock, "The timber comes in 3 metre lengths", project=plan)
    assert changed_lines(built(env_b)) == [], "a project with nothing of theirs open in it"
    make(store, "action", text="Order the timber", owners=[{"person": me(cfg)}], status="open", project=plan)
    assert [x.link for x in changed_lines(built(env_b))] == [("fact", shed)]


def test_a_detail_says_the_day_it_was_recorded_for(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    a_detail(store, clock, "The deposit is taken on the day", on=NOW.date().isoformat())
    lesson = a_meeting(store, "Piano lesson", at(0, "09:05"), at(0, "10:00"))
    a_detail(store, clock, "The lesson room is on the second floor", event=lesson)
    assert {x.text: x.day for x in changed_lines(built(env_b))} == {
        "The deposit is taken on the day": NOW.date().isoformat(),
        "The lesson room is on the second floor": None,
    }


def test_a_card_that_kept_its_lines_asks_which_of_their_to_dos_are_over(day_client):
    http, store, _, cfg, clock, _ = day_client
    mine = {"owners": [{"person": cfg.workspace.user.person}]}
    done = make(store, "action", text="Return the router", status="done", **mine)
    dropped = make(store, "action", text="Book a second van", status="dropped", dropped_reason="Not needed", **mine)
    still = make(store, "action", text="Send the sizes", **mine)
    asked = http.get("/api/brief/closed", params={"todo": [done, dropped, still]})
    assert asked.status_code == 200, asked.text
    assert asked.json() == {"closed": {done: "done", dropped: "dropped"}}
    assert http.get("/api/brief/closed").status_code == 422


def test_a_detail_never_comes_before_a_changed_date_and_leaves_the_day_to_its_next_meeting(env_b):
    ws, cfg, store, clock = env_b
    read_all(store)
    lesson = a_meeting(store, "Piano lesson", at(0, "09:05"), at(0, "10:00"))
    detail = a_detail(store, clock, "The lesson room is on the second floor", event=lesson)
    found = built(env_b)
    assert [x.link for x in changed_lines(found)] == [("fact", detail)]
    assert (found.next_meeting.text, found.next_meeting.at, found.next_meeting.statement) == (
        "Piano lesson",
        "09:05",
        "confirmed",
    )
    # A date that moved earlier than the detail came in still comes first, and then nothing else has to open the day.
    moved = an_invitation(store, clock, NOW - timedelta(days=3), "Print call", at(1, "10:30"), at(1, "11:30"))
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", moved, _RULE, start=at(1, "14:00"), end=at(1, "15:00"))
    clock.now = NOW
    found = built(env_b)
    assert [x.kind for x in changed_lines(found)] == ["invitation", "fact"]
    assert found.next_meeting is None


# ---- the approved quiet and busy days -----------------------------------------------------------------------------


@pytest.fixture
def day_client(tmp_path):
    """The app with the brief's clock and the store's clock both on `NOW`, a job added beside Personal, and every source
    that is on checked a minute ago: two sides, nothing waiting."""
    from tests.conftest import without_first_go

    ws, _ = _build(tmp_path, template=DEMO_B)
    without_first_go(ws.config_dir)
    cfg = ws.config(env=ZONE_UTC, flags={"server.base_path": "/"})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    clock = Clock()
    app.state.store.clock = clock
    app.state.worker.now = lambda: clock.now
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        made = http.post("/api/setup/business", json={"name": "Weekday job", "kind": "job"})
        assert made.status_code == 200, made.text
        app.state.worker.apply_live()
        yield http, app.state.store, ws, cfg, clock, made.json()["project"]


def test_the_busy_day_says_what_changed_its_concrete_consequence_and_what_to_prepare_next(day_client):
    from engine import sides
    from engine.today_queue import queue

    http, store, ws, cfg, clock, job = day_client
    read_all(store)
    view = store.read()
    personal = sides.personal_project(view, cfg)
    assert personal and job != personal, "two sides"
    mira = person(store)
    # A meeting the person was asked to, moved overnight so that it now overlaps another entry.
    dentist = a_meeting(store, "Dentist", at(0, "10:00"), at(0, "11:00"), project=personal)
    moved = an_invitation(
        store, clock, NOW - timedelta(days=3), "Print call", at(0, "14:00"), at(0, "15:00"), project=job
    )
    clock.now = NOW - timedelta(hours=3)
    update(store, "event", moved, _RULE, start=at(0, "10:30"), end=at(0, "11:30"))
    clock.now = NOW
    # A later meeting today with an attendee the person owes something due today.
    review = a_meeting(
        store,
        "Design review",
        at(0, "16:00"),
        at(0, "17:00"),
        attendees=[{"person": mira, "response": "accepted"}],
        project=personal,
    )
    owed = make(
        store,
        "action",
        text="Send the drawings",
        owners=[{"person": me(cfg)}],
        promised_to=[mira],
        due=day(0),
        project=job,
    )
    body = http.get("/api/brief", params={"form": "morning"}).json()
    sections = {s["key"]: s["lines"] for s in body["sections"]}
    # What changed: the moved meeting, a confirmed fact with its link.
    (changed,) = [x for x in sections["changed"] if x["link"] == {"kind": "event", "id": moved}]
    assert (changed["kind"], changed["change"], changed["statement"]) == ("invitation", "moved", "confirmed")
    assert changed["day"] == day(0) and changed["at"] and changed["from_at"] and changed["at"] != changed["from_at"]
    # Its concrete consequence, from two records, naming the other entry.
    (why,) = changed["related"]
    assert (why["kind"], why["change"], why["statement"], why["other"]) == (
        "consequence",
        "clash_made",
        "consequence",
        "Dentist",
    )
    assert dentist
    # What to prepare next: the later meeting with what is owed to its attendee, linking that meeting's prep.
    (prepare,) = sections["prepare"]
    assert (prepare["kind"], prepare["text"], prepare["link"]) == (
        "prepare",
        "Design review",
        {"kind": "event", "id": review},
    )
    assert prepare["at"]
    (commitment,) = prepare["related"]
    assert (commitment["link"], commitment["state"], commitment["statement"]) == (
        {"kind": "action", "id": owed},
        "due_before",
        "confirmed",
    )
    assert http.get(f"/api/meetings/{review}/prep").status_code == 200, "the link opens the existing prep"
    # The decision waiting is reached through Today's own line: one control, on Today.
    keys = {q.key: q for q in queue(ws, store, cfg, NOW)}
    (need,) = [x for x in sections["today"] if x["kind"] == "on_today" and x["change"] == "need"]
    assert need["queue"] in keys and keys[need["queue"]].kind in brief.YES_KINDS
    # Verified sources, a day with things to say, every line with its statement and its side.
    assert body["coverage"]["state"] == "ready" and body["quiet"] is False
    every = [x for lines in sections.values() for x in lines]
    every += [r for x in list(every) for r in x["related"]]
    assert all(x["statement"] in ("confirmed", "consequence", "proposed", "done") for x in every)
    sides_seen = {x["side"] for x in every if x["link"] is not None}
    assert {job, personal} <= sides_seen, "lines on both sides carry their side"
    assert all("side" in x for x in every)


def test_the_quiet_day_says_it_is_quiet_on_what_it_rests_and_shows_only_useful_preparation(tmp_path):
    ws, _ = _build(tmp_path)
    store = Store(ws.db_path, cfg=ws.config(env=ZONE_UTC), clock=Clock())
    try:
        who = make(store, "person", full_name="Oren Fictional")
        cfg = ws.config(env={**ZONE_UTC, "COCKPIT__WORKSPACE__USER__PERSON": who})
        mira = person(store)
        read_all(store)
        # (ii) Nothing changed, nothing to prepare: plainly quiet, no section of any kind.
        plain = brief.build(ws, store, cfg, NOW, "morning")
        assert plain.quiet and plain.sections == []
        assert plain.coverage.state == "ready" and datetime.fromisoformat(plain.coverage.checked_by) == CHECKED
        # (i) A meeting later today with an open commitment to its attendee: quiet about changes, and the one useful
        # thing to prepare is shown with its prep link.
        review = a_meeting(
            store,
            "Design review",
            at(0, "14:00"),
            at(0, "15:00"),
            attendees=[{"person": mira, "response": "accepted"}],
        )
        owed = make(
            store,
            "action",
            text="Send the drawings",
            owners=[{"person": who}],
            promised_to=[mira],
        )
        found = brief.build(ws, store, cfg, NOW, "morning")
        assert [s.key for s in found.sections] == ["prepare"], "nothing changed, nothing at risk, nothing to decide"
        assert found.coverage.state == "ready" and datetime.fromisoformat(found.coverage.checked_by) == CHECKED
        (line,) = found.sections[0].lines
        assert (line.kind, line.link, line.at) == ("prepare", ("event", review), "14:00")
        assert [(r.link, r.state) for r in line.related] == [(("action", owed), None)]
        assert datetime.fromisoformat(found.prepared_at) == NOW
    finally:
        store.close()


def test_the_week_ahead_says_which_source_it_is_made_without_until_the_source_reads_again(client):
    http, store, _ = client
    now = datetime.now(UTC)
    read(store, "cal", when=now)
    last = now - timedelta(days=2)
    read(store, "mail", when=last)
    said = http.get("/api/week-ahead").json()["coverage"]
    behind = next(s for s in said["sources"] if s["source"] == "mail")
    assert behind["status"] != "current" and behind["label"] == "Work mail"
    assert datetime.fromisoformat(behind["last_checked_at"]) == last
    read(store, "mail", when=now)
    said = http.get("/api/week-ahead").json()["coverage"]
    assert next(s for s in said["sources"] if s["source"] == "mail")["status"] == "current"
