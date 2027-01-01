"""One schedule in four views (design 7.7): Day, Week, Month and the Timeline hold the same things on the same days,
each marked as what it is. A saved day (a renewal, a deadline, a bill) is a thing of the day that takes no time; what a
to-do already says of a day isn't listed a second time; and what reads the calendar alone is told nothing of either."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import dated_facts
from engine.schedule import clashes_and_left_out, schedule
from engine.workspace import init_workspace
from tests.e2e_just_me import the_person
from tests.test_views import CTX, TOKEN, Env

NOW = datetime(2026, 10, 14, 14, 0, tzinfo=UTC)  # a Wednesday; the week starts on Monday the 12th
MONTH = date(2026, 9, 28)  # the first day of October's six weeks
DAYS = 42


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", git=False, you=the_person())
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        app.state.worker.now = lambda: NOW
        yield Env(client, app.state.store, cfg, app)


def add(env, kind, data):
    with env.store.transaction() as tx:
        return tx.create(kind, data, CTX).id


def todo(env, text, due, **more):
    return add(env, "action", {"text": text, "owners": [{"person": env.me}], "due": due, **more})


def fact(env, text, on, kind, **more):
    return add(env, "fact", {"text": text, "on": on, "on_kind": kind, **more})


def message(env, title, sender="billing@example.com"):
    return add(
        env,
        "source",
        {
            "received_at": NOW,
            "kind": "mail",
            "title": title,
            "content_hash": "0" * 64,
            "trust": "untrusted",
            "sender": sender,
        },
    )


def read(env, start, days):
    return env.client.get("/api/schedule", params={"from": start.isoformat(), "days": days}).json()


def said(entry):
    """What a view says of one thing: what it is, which, its words, where it stands and what it is filtered by."""
    keys = (
        "kind",
        "snapshot",
        "title",
        "state",
        "cancelled",
        "day_kind",
        "side",
        "sides",
        "views",
        "in_project",
        "slot",
    )
    return (*(str(entry[k]) for k in keys), str([o["name"] for o in entry["whose"]]))


def by_day(page):
    return {d["date"]: {said(e) for e in [*d["all_day"], *d["timed"]]} for d in page["days"]}


def on(env, day):
    [found] = schedule(env.store, env.cfg, NOW, date.fromisoformat(day), 1)
    return [(e.kind, e.item.snapshot) for e in found.all_day]


def a_month(env):
    """October, made up: meetings, a trip, a called-off dinner, a daily repeat, a parcel, to-dos of every kind, a target
    day and the saved days messages told of."""
    other = add(env, "person", {"full_name": "Gideon"})
    add(env, "event", {"title": "Review the plan", "start": "2026-10-15T10:00:00+00:00", "project": env.both})
    add(env, "event", {"title": "Site visit", "start": "2026-10-19", "end": "2026-10-21", "project": env.both})
    add(
        env,
        "event",
        {
            "title": "Stand-up",
            "start": "2026-10-26T09:00:00+00:00",
            "end": "2026-10-26T09:15:00+00:00",
            "repeat": {"every": "day", "until": "2026-10-30"},
        },
    )
    add(env, "event", {"title": "Dinner", "start": "2026-10-16T19:00:00+00:00", "cancelled": True})
    add(env, "event", {"title": "Paper", "start": "2026-10-20", "delivery": {"order": "O-1", "dated": True}})
    todo(env, "Send the quote", "2026-10-16", project=env.both)
    todo(env, "Share the draft", "2026-10-17", project=env.both, promised_to=[other], basis="said")
    todo(env, "Send the invoice", "2026-10-13")
    todo(env, "Pay the deposit", "2026-10-13", status="done")
    todo(env, "Order the paper", "2026-10-22", on_hold={"waiting_for": "the sizes", "since": "2026-10-01"})
    todo(env, "Maybe the 23rd", "2026-10-23", due_check=True)
    add(env, "action", {"text": "Send the drawings", "owners": [{"person": other}], "due": "2026-10-21"})
    fact(env, "The domain name renews", "2026-10-22", "renewal", project=env.both, on_asks="nothing")
    fact(env, "The return window closes", "2026-10-16", "deadline", on_asks="act")
    fact(env, "The kettle's warranty ends", "2026-10-31", "warranty")
    fact(env, "The power bill is paid on its own", "2026-10-15", "bill")
    with env.store.transaction() as tx:
        found = tx.get("project", env.both)
        tx.update("project", env.both, {"target": "2026-10-30"}, CTX, read_version=found.version)


def test_day_week_month_and_timeline_hold_the_same_things_on_every_day_of_a_month(env):
    a_month(env)
    month = by_day(read(env, MONTH, DAYS))
    days = [MONTH + timedelta(days=n) for n in range(DAYS)]
    for day in days:
        assert by_day(read(env, day, 1)) == {day.isoformat(): month[day.isoformat()]}
    for start in days[::7]:
        week = by_day(read(env, start, 7))
        assert week == {d: month[d] for d in week}
    page = env.client.get("/api/schedule/timeline", params={"from": MONTH.isoformat(), "range": "ten_weeks"}).json()
    timeline = {d.isoformat(): set() for d in days}
    for item in (i for lane in page["lanes"] for i in lane["items"]):
        one, last = date.fromisoformat(item["start"]), date.fromisoformat(item["end"])
        while one <= last:
            if one.isoformat() in timeline:
                timeline[one.isoformat()].add(said(item["entry"]))
            one += timedelta(days=1)
    assert timeline == month
    # Every kind of thing is in the month, so the views agree about something.
    kinds = {(t[0], t[3]) for things in month.values() for t in things}
    assert {k for k, _ in kinds} == {"own", "delivery", "due", "target", "fact"}
    assert {s for k, s in kinds if k == "due"} == {"open", "on_hold", "overdue", "done", "to_check"}


def test_a_saved_day_is_all_day_says_what_it_is_and_names_what_it_was_read_from(env):
    mail = message(env, "Your plan")
    told = fact(
        env, "The plan renews", "2026-10-22", "renewal", source=mail, evidence={"source": mail, "quote": "renews then"}
    )
    typed = fact(env, "The lease ends", "2026-10-22", "expiry")
    [day] = read(env, date(2026, 10, 22), 1)["days"]
    assert day["timed"] == []
    found = {e["snapshot"]: e for e in day["all_day"]}
    assert set(found) == {told, typed}
    assert (found[told]["kind"], found[told]["day_kind"], found[told]["source"]) == ("fact", "renewal", mail)
    assert found[told]["quote"] == "renews then" and found[told]["slot"] == "all_day"
    assert (found[typed]["day_kind"], found[typed]["source"], found[typed]["quote"]) == ("expiry", "", None)


def test_what_a_to_do_says_of_a_day_is_not_listed_beside_it_and_alike_words_alone_join_nothing(env):
    mail, another = message(env, "The form"), message(env, "The form, again", "office@example.com")
    due = "2026-10-20"
    form = todo(env, "Return the form", due, source=mail)
    fact(env, "The form has to be back", due, "deadline", source=mail)
    call = todo(env, "Call the office", due)
    fact(env, "The office closes the list", due, "deadline", about=call)
    alike = fact(env, "Return the form", due, "deadline", source=another)
    later = fact(env, "The list is published", "2026-10-21", "deadline", source=mail)
    assert set(on(env, due)) == {("due", form), ("due", call), ("fact", alike)}
    assert on(env, "2026-10-21") == [("fact", later)]  # the to-do says nothing of this day


def test_a_finished_to_do_still_says_the_day_and_one_dropped_or_past_due_does_not(env):
    # One past due stands at today, so nothing else says what its day was: the same in a week that holds both days.
    due = "2026-10-13"
    mails = [message(env, f"Notice {n}", f"n{n}@example.com") for n in range(3)]
    facts = [fact(env, f"Notice {n} ends", due, "deadline", source=m) for n, m in enumerate(mails)]
    paid = todo(env, "Pay for notice 0", due, status="done", source=mails[0])
    late = todo(env, "Send it", due, source=mails[1])
    todo(env, "Forget it", due, status="dropped", source=mails[2])
    assert on(env, due) == [("fact", facts[1]), ("fact", facts[2]), ("due", paid)]
    week = {d["date"]: [e["snapshot"] for e in d["all_day"]] for d in read(env, date(2026, 10, 12), 7)["days"]}
    assert week[due] == [facts[1], facts[2], paid] and week["2026-10-14"] == [late]


def test_another_thing_of_the_same_message_keeps_its_day_on_every_view(env):
    """S-3273: a to-do from the same message for the same day says nothing of the rest the message tells."""
    mail, due = message(env, "The autumn letter"), "2026-10-22"
    form = todo(env, "Return the camp form", due, source=mail)
    fact(env, "The camp form has to be back", due, "deadline", source=mail)
    parking = fact(env, "The parking permit expires", due, "expiry", source=mail)
    assert set(on(env, due)) == {("due", form), ("fact", parking)}


def test_a_thing_told_twice_is_one_and_a_replaced_day_is_none(env):
    mail = message(env, "Plan")
    fact(env, "The plan renews", "2026-10-22", "renewal", source=mail)
    fact(env, "The plan renews", "2026-10-22", "renewal", source=mail)
    assert len(on(env, "2026-10-22")) == 1
    old = fact(env, "The list closes", "2026-10-26", "deadline")
    new = fact(env, "The list closes later", "2026-10-27", "deadline", supersedes=old)
    assert on(env, "2026-10-26") == [] and on(env, "2026-10-27") == [("fact", new)]


def test_a_payment_the_person_has_seen_stays_on_its_day(env):
    bill = fact(env, "The power bill is paid on its own", "2026-10-15", "bill")
    dated_facts.put_fact_away(env.store, env.cfg, [bill], dated_facts.DONE, NOW)
    assert on(env, "2026-10-15") == [("fact", bill)]


def test_a_saved_day_takes_no_time_never_clashes_and_is_not_in_what_reads_the_calendar_alone(env):
    from engine.day_calendar import busy
    from engine.today import agenda

    day = date(2026, 10, 15)
    add(env, "event", {"title": "Review", "start": "2026-10-15T10:00:00+00:00", "end": "2026-10-15T11:00:00+00:00"})
    before = (
        [i.title for i in agenda(env.store, env.cfg, NOW, through=day, start=day)],
        busy(env.store, env.cfg, NOW, day, day, all_day=True),
    )
    fact(env, "The return window closes", day.isoformat(), "deadline", on_asks="act")
    with env.store.transaction() as tx:
        found = tx.get("project", env.both)
        tx.update("project", env.both, {"target": day.isoformat()}, CTX, read_version=found.version)
    assert len(on(env, day.isoformat())) == 2
    assert clashes_and_left_out(env.store, env.cfg, NOW, day, 1) == ([], [])
    assert before == (
        [i.title for i in agenda(env.store, env.cfg, NOW, through=day, start=day)],
        busy(env.store, env.cfg, NOW, day, day, all_day=True),
    )
    assert "return window" not in env.client.get("/api/today").text


def test_six_weeks_read_the_facts_once(env, monkeypatch):
    from engine.storage.store import Tx

    for n in range(30):
        fact(env, f"Notice {n} ends", (MONTH + timedelta(days=n)).isoformat(), "deadline")
    asked = []
    real = Tx.shared_having
    monkeypatch.setattr(
        Tx, "shared_having", lambda self, kind, fields: (asked.append((kind, fields)), real(self, kind, fields))[1]
    )
    assert sum(len(d["all_day"]) for d in read(env, MONTH, DAYS)["days"]) == 30
    assert asked.count(("fact", ("on",))) == 1


def test_a_projects_own_days_say_what_they_are_and_somebody_elses_day_is_no_deadline(env):
    begun = fact(env, "The harbor lights began", "2026-10-22", "started")
    theirs = fact(env, "The office writes back by then", "2026-10-22", "deadline", on_asks="nothing")
    found = {e["snapshot"]: e["day_kind"] for d in read(env, date(2026, 10, 22), 1)["days"] for e in d["all_day"]}
    assert found[begun] == "started" and found[theirs] is None
