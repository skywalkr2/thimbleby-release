"""Every kind of line on Today has a way out (S-2851): Not now that brings it back, a way of its own, or a stated reason
it must be answered. A dated fact can be done, put off to a day it names, or not needed, each with Undo; what isn't
needed teaches about its sender only; one thing told twice is one line."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from engine import brief, dated_facts, learn, line_ways, suggestions, timeline, week_ahead
from engine.storage import WriteContext
from engine.today_queue import KINDS, Line, queue
from tests.test_dated_facts import NOW, build, make

WEB = Path(__file__).parents[1] / "web" / "src"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.ways")
DAY = NOW.date() + timedelta(days=20)
SENDER = "Lantern Cloud <alerts@lanterns.example>"


# ---- the table -------------------------------------------------------------------------------------------------------


def test_every_kind_of_line_has_a_way_out_or_the_reason_it_must_be_answered():
    places = [set(line_ways.LATER), {line_ways.DATED}, set(line_ways.OWN), set(line_ways.MUST_STAY)]
    places.append(set(line_ways.INSIDE_ANOTHER))
    for kind in KINDS:
        assert sum(kind in place for place in places) == 1, f"{kind} has no way out, or two places say how it goes"
    assert set().union(*places) == set(KINDS), "the table names a kind that Today no longer has"
    assert all(len(why.split()) > 4 for why in line_ways.MUST_STAY.values())


def test_each_way_of_its_own_is_a_button_the_screens_draw():
    wording = json.loads((WEB / "wording" / "en.json").read_text(encoding="utf-8"))
    drawn = "\n".join(p.read_text(encoding="utf-8") for p in WEB.rglob("*.tsx") if ".test." not in p.name)
    for kind, key in line_ways.OWN.items():
        assert key in wording and f'"{key}"' in drawn, f"{kind}: {key} is on no screen"


def test_only_what_waits_for_an_answer_that_nobody_else_can_give_is_left_without_a_way():
    assert {"question", "decision", "who_is", "owner"} <= set(line_ways.LATER)
    assert {"send", "sends", "restart", "paused"} <= set(line_ways.MUST_STAY)


# ---- Not now on a line that waits ------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = build(tmp_path)
    yield ws, cfg, store
    store.close()


def split_of(cfg, store, line, now=NOW):
    return suggestions.split(cfg, store.read(), [line], now).shown


def test_a_question_put_off_comes_back_by_itself_and_sooner_when_it_is_needed_sooner(env):
    _, cfg, store = env
    today = NOW.date()
    days = cfg.steward.attention.question_again_days
    line = Line(key="question:Q-1", group="decide", kind="question", questions=["Q-1"])
    assert line_ways.back_on(cfg, line, today) == today + timedelta(days=days)
    line.needed_by = (today + timedelta(days=1)).isoformat()
    assert line_ways.back_on(cfg, line, today) == today + timedelta(days=1)
    line.needed_by = today.isoformat()
    assert line_ways.back_on(cfg, line, today) == today + timedelta(days=1), "never the same day"

    signal = suggestions.snooze(store, cfg, line.key, [], today + timedelta(days=1), NOW)
    assert split_of(cfg, store, line) == []
    assert split_of(cfg, store, line, NOW + timedelta(days=1)) == [line]
    assert suggestions.take_back(store, signal) and split_of(cfg, store, line) == [line]


def test_a_line_for_several_things_comes_back_when_it_holds_something_new_and_not_when_one_is_done(env):
    _, cfg, store = env
    line = Line(key="overdue", group="risk", kind="overdue", actions=["ACT-1", "ACT-2"], count=2)
    suggestions.snooze(store, cfg, line.key, [], NOW.date() + timedelta(days=1), NOW, line_ways.holds(line))
    line.actions = ["ACT-2"]
    assert split_of(cfg, store, line) == []
    line.actions = ["ACT-2", "ACT-3"]
    assert split_of(cfg, store, line) == [line]


def test_putting_a_line_off_again_and_again_hides_no_other_line_of_its_kind(env):
    _, cfg, store = env
    for n in range(12):
        suggestions.snooze(store, cfg, f"question:Q-{n}", [], NOW.date() + timedelta(days=2), NOW)
    other = Line(key="question:Q-99", group="decide", kind="question", questions=["Q-99"])
    assert split_of(cfg, store, other) == [other]


# ---- a dated fact ----------------------------------------------------------------------------------------------------


def told(store, text, *, title="Your key", sender=SENDER, quote=None, day=DAY, kind="expiry", of=None, n=[0]):  # noqa: B006
    """A dated fact read from a mail, whose reminder has come."""
    n[0] += 1
    with store.transaction() as tx:
        if of is None:
            source = {"kind": "mail", "title": title, "content_hash": f"h{n[0]}", "trust": "untrusted"}
            watched = {"source": "post", "key": f"m{n[0]}", "change": "new"}
            of = tx.create("source", source | {"received_at": NOW.isoformat(), "watched": watched}, _TEST).id
            snap = {
                "source": "post",
                "key": f"m{n[0]}",
                "content_hash": f"h{n[0]}",
                "title": title,
                "seen_at": NOW.isoformat(),
            }
            tx.create("snapshot", snap | {"message": {"sender": sender}}, _TEST)
        fact = {
            "text": text,
            "source": of,
            "evidence": {"source": of, "quote": quote or text},
            "trust": "untrusted",
            "on": day.isoformat(),
            "on_kind": kind,
            "remind_at": (NOW - timedelta(hours=1)).isoformat(),
        }
        return tx.create("fact", fact, _TEST).id


def lines(env, now=NOW):
    ws, cfg, store = env
    return [x for x in queue(ws, store, cfg, now) if x.kind == "date_reminder"]


def test_a_dated_fact_that_is_done_is_told_nowhere_until_taken_back(env):
    ws, cfg, store = env
    fact = told(store, "The lantern key expires")
    (line,) = lines(env)
    assert line_ways.ways(line) == ["done", "later", "not_needed"]
    signal = dated_facts.put_fact_away(store, cfg, line.facts, dated_facts.DONE, NOW)
    assert lines(env) == []
    assert fact not in [i.id for i in week_ahead._fact_items(store, NOW.date(), DAY)]
    assert store.read().get("fact", fact).data["text"], "the fact stays on record"
    assert not [r for r in store.read().list("request") if learn.is_learning(r.data["task"])], "done teaches nothing"
    assert suggestions.take_back(store, signal) and [x.fact for x in lines(env)] == [fact]


def test_a_payment_the_person_has_seen_goes_from_today_and_still_stands_on_the_timeline(env):
    """S-3242: "Got it" on an automatic payment is only about the reminder: the payment and its day stay on record."""
    _, cfg, store = env
    fact = told(store, "The house payment is withdrawn automatically", kind="bill")
    (line,) = lines(env)
    assert line.state == "bill" and "done" in line_ways.ways(line)
    before = store.read().get("fact", fact)
    signal = dated_facts.put_fact_away(store, cfg, line.facts, dated_facts.DONE, NOW)
    assert lines(env) == [] and lines(env, NOW + timedelta(days=1)) == [], "it doesn't come back by itself"
    after = store.read().get("fact", fact)
    assert (after.version, after.data) == (before.version, before.data)
    lanes = timeline.timeline(store, cfg, NOW, start=DAY - timedelta(days=2), range_name="week").lanes
    assert [(i.id, i.start, i.detail) for lane in lanes for i in lane.items] == [(fact, DAY, "bill")]
    assert not [r for r in store.read().list("request") if learn.is_learning(r.data["task"])], "it teaches nothing"
    assert suggestions.take_back(store, signal) and [x.fact for x in lines(env)] == [fact]


def test_remind_me_later_offers_days_up_to_the_day_and_the_line_returns_on_the_one_picked(env):
    _, cfg, store = env
    soon = NOW.date() + timedelta(days=5)
    told(store, "The lantern key expires", day=soon)
    (line,) = lines(env)
    offered = [d["on"] for d in line.snooze_days]
    assert offered[-1] == soon.isoformat() and offered == sorted(set(offered))
    back = NOW.date() + timedelta(days=line.snooze_days[0]["days"])
    suggestions.snooze(store, cfg, line.key, line.facts, back, NOW)
    assert lines(env) == [] and len(lines(env, NOW + timedelta(days=line.snooze_days[0]["days"]))) == 1
    assert dated_facts.later_days(cfg, NOW.date(), NOW.date()) == [], "on the day itself there is no later"


def test_what_isnt_needed_teaches_about_that_sender_and_no_other(env):
    ws, cfg, store = env
    fact = told(store, "The lantern key expires")
    other = told(store, "The boat permit expires", sender="Harbor Office <office@harbor.example>", title="Permit")
    line = next(x for x in lines(env) if x.fact == fact)
    signal = dated_facts.put_fact_away(store, cfg, line.facts, dated_facts.NOT_NEEDED, NOW)
    assert [x.fact for x in lines(env)] == [other], "nothing else of the kind goes"
    (request,) = [r for r in store.read().list("request") if learn.is_learning(r.data["task"])]

    def refused(op) -> bool:
        return learn.reach_misses_correction(store.read(), request.data, op) is not None

    from engine.ops import LessonAddOp, RuleAddOp

    assert not refused(LessonAddOp(text="Key expiries from Lantern Cloud are recorded without a reminder."))
    assert refused(LessonAddOp(text="Expiry dates need no reminder."))
    assert refused(RuleAddOp.model_construct(op="rule.add", text="Lantern Cloud expiries never show"))
    assert "Lantern Cloud" in store.read().get("signal", signal).data["note"]
    assert "@" not in store.read().get("signal", signal).data["note"], "a lesson never holds an address"

    assert suggestions.take_back(store, signal) and len(lines(env)) == 2
    assert store.read().get("request", request.id).data["state"] == "done", "taken back, it teaches nothing"


def test_with_no_sender_known_nothing_is_learned(env):
    _, cfg, store = env
    fact = make(store, "fact", text="The shed permit expires", on=DAY.isoformat(), on_kind="expiry")
    dated_facts.put_fact_away(store, cfg, [fact], dated_facts.NOT_NEEDED, NOW)
    assert not [r for r in store.read().list("request") if learn.is_learning(r.data["task"])]


def test_the_screens_routes_put_a_dated_fact_away_and_bring_it_back(tmp_path):
    from api.app import create_app
    from engine.workspace import init_workspace
    from tests import test_sides as shared

    ws = init_workspace(tmp_path / "ws", git=False, you="Pat Example")
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False, "steward.hold_outside_hours": False})
    app = create_app(ws, cfg, shared.TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with shared.TestClient(app, headers={"Authorization": f"Bearer {shared.TOKEN}"}) as client:
        moment = app.state.worker.now()
        told(app.state.store, "The lantern key expires", day=moment.date() + timedelta(days=20))

        def shown():
            return [x for x in client.get("/api/today/queue").json() if x["kind"] == "date_reminder"]

        (line,) = shown()
        assert line["ways"] == ["done", "later", "not_needed"] and "facts" not in line
        for how in ("done", "not_needed"):
            put = client.post("/api/date-reminders/put-away", json={"key": line["key"], "how": how}).json()
            assert shown() == []
            assert client.post(f"/api/suggestions/not-now/{put['signal']}/undo").status_code == 200
            assert shown() == [line]
        wrong = client.post("/api/suggestions/not-now", json={"key": line["key"], "until": "2020-01-01"})
        assert wrong.status_code == 422 and shown() == [line], "only a day it offers"
        until = line["snooze_days"][0]["on"]
        assert client.post("/api/suggestions/not-now", json={"key": line["key"], "until": until}).json()["until"]
        assert shown() == []


# ---- one thing, told twice -------------------------------------------------------------------------------------------


def test_one_thing_told_by_two_mails_or_twice_in_one_is_one_line_and_goes_as_one(env):
    ws, cfg, store = env
    title = "Reminder: your API key expires in 20 days"
    first = told(store, "API key 'lamp-west' expires", title="Your API key expires soon")
    second = told(store, f"API key 'lamp-west' expires {DAY:%B} {DAY.day}, {DAY.year}", title=title)
    source = store.read().get("fact", first).data["source"]
    third = told(store, "API key 'lamp-west' expires", of=source)
    (line,) = lines(env)
    assert line.facts == [first, second, third] and line.key == f"date_reminder:{first}"
    assert len([x for x in brief._dated(day_of(env)) if x.kind == "dated"]) == 1
    dated_facts.put_fact_away(store, cfg, line.facts, dated_facts.DONE, NOW)
    # The same mail sent once more says nothing new.
    told(store, "API key 'lamp-west' expires", title=title)
    assert lines(env) == []


def day_of(env):
    from types import SimpleNamespace

    _, cfg, store = env
    cfg.steward.brief.dated_risk_days = 60
    return SimpleNamespace(cfg=cfg, today=NOW.date(), view=store.read())


@pytest.mark.parametrize(
    "second",
    [
        {"text": "API key 'lamp-east' expires"},  # another key
        {"text": "API key 'lamp-west' expires", "day": DAY + timedelta(days=1)},  # another day
        {"text": "API key 'lamp-west' expires", "kind": "renewal"},  # another kind of day
        {"text": "API key 'lamp-west' expires", "sender": "Other Cloud <post@other.example>"},  # somebody else's
        {"text": "The key expires", "title": "Boathouse key"},  # said in words that could be either's
    ],
)
def test_two_different_things_are_two_lines(env, second):
    _, _, store = env
    told(store, "API key 'lamp-west' expires", title="Lamphouse key")
    told(store, **second)
    assert len(lines(env)) == 2


def test_two_plans_worded_alike_in_differently_named_mails_are_two_lines(env):
    _, _, store = env
    told(store, "Your subscription expires", title="Your Music plan")
    told(store, "Your subscription expires", title="Your Storage plan")
    assert len(lines(env)) == 2
