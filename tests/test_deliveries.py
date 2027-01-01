"""Dates with no year and deliveries (decisions 2026-10-28; roadmap P85). The applier gives a month and day (`--MM-DD`)
its year from the day the input came; an `event.add` with a `delivery` keeps one entry per order or parcel, however many
mails come about it. Retailers, carriers and numbers here are invented."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from engine import held_steps, schedule, today
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import Context, Inputs, apply_as_person, apply_changeset, check
from engine.config.schema import CarrierPage
from engine.dispatcher import process, undo_changeset
from engine.intake import hand_in
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

_ENGINE = WriteContext("engine", "trusted", "test")
#: Made-up addresses are built from this, so no address is written out whole.
WEB = "https" + "://"
RECEIVED = "2026-10-28"
RETAILER = "Parcel from the corner shop"
ORDER_A, ORDER_B = "ORD-4471-20", "ORD-9021-07"
TRACKING_A, TRACKING_B = "TRK000123456", "TRK000654321"
CARRIER = "Example Freight"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC"})
    # The made-up carrier these tests use is the workspace's own: the app ships only real carriers.
    cfg.ui.today.delivery_carriers_extra = [
        CarrierPage(
            id="made-up-freight", words=["example", "freight"], page="tracking.example.com/track?number={number}"
        )
    ]
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def mail(store, received: str = RECEIVED, sender: str | None = None, project: str | None = None) -> tuple[str, str]:
    """A saved message received on a day, and the request that read it: what the received day is read from. With a
    `sender` it is a watched mail with its snapshot, so the shop is known; with a `project` the request is about it."""
    at = f"{received}T09:00:00+00:00"
    key = f"k{received}{sender}"
    with store.transaction() as tx:
        fields: dict[str, Any] = {}
        if sender is not None:
            fields = {"watched": {"source": "inbox", "key": key, "change": "new", "by_you": False}}
            tx.create(
                "snapshot",
                {
                    "source": "inbox",
                    "key": key,
                    "title": "A mail about an order",
                    "content_hash": "0" * 64,
                    "seen_at": at,
                    "message": {"sender": sender},
                },
                _ENGINE,
            )
        source = tx.create(
            "source",
            {
                "received_at": at,
                "kind": "watched:mailbox",
                "title": "A mail about an order",
                "content_hash": "0" * 64,
                "trust": "untrusted",
                **fields,
            },
            _ENGINE,
        ).id
        request = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "source": source,
                "created_at": at,
                **({"project": project} if project else {}),
            },
            _ENGINE,
        ).id
    return request, source


def apply(
    env,
    ops: list[dict[str, Any]],
    *,
    received: str = RECEIVED,
    raw: str | None = None,
    sender: str | None = None,
    project: str | None = None,
) -> str:
    """Apply ops as the assistant would for a mail received on `received`; the input text is the ops' quotes."""
    _, cfg, store = env
    text = raw if raw is not None else " ".join(o["evidence"]["quote"] for o in ops)
    request, source = mail(store, received, sender, project)
    cs = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    ctx = Context(
        store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs(request, source, text, "", "untrusted")
    )
    return apply_changeset(cs, [], ctx, run=None)


def statuses(store, cs_id: str) -> list[str]:
    return [o["status"] for o in store.read().get("changeset", cs_id).data["ops"]]


def event_op(quote: str, start: str | None = None, end: str | None = None, **more: Any) -> dict[str, Any]:
    op: dict[str, Any] = {"op": "event.add", "title": "Delivery", "evidence": {"quote": quote}, **more}
    if start is not None:
        op["start"] = start
    if end is not None:
        op["end"] = end
    return op


def delivery_op(
    quote: str,
    start: str | None = None,
    end: str | None = None,
    *,
    order: str | None = ORDER_A,
    tracking: str | None = None,
    carrier: str | None = None,
    status: str = "on_its_way",
    **more: Any,
) -> dict[str, Any]:
    parcel = {"order": order, "tracking": tracking, "carrier": carrier, "status": status}
    return event_op(quote, start, end, delivery={k: v for k, v in parcel.items() if v is not None}, **more)


def entries(store) -> list[Any]:
    return store.read().list("event")


def only(store) -> Any:
    [entry] = entries(store)
    return entry


# ---- a date with no year -------------------------------------------------------------------------------------------


def test_a_window_with_no_year_takes_the_year_of_the_day_the_mail_came(env):
    _, _, store = env
    cs_id = apply(env, [event_op("Delivery: Oct 30-Nov 5", "--10-30", "--11-05")])
    assert statuses(store, cs_id) == ["applied"]
    entry = only(store)
    assert (entry.data["start"], entry.data["end"]) == ("2026-10-30", "2026-11-05")
    ledgered = store.read().get("changeset", cs_id).data["ops"][0]["op"]
    assert (ledgered["start"], ledgered["end"]) == ("2026-10-30", "2026-11-05")  # the ledger holds full dates too


def test_a_window_across_the_new_year_ends_in_the_next_year(env):
    _, _, store = env
    apply(env, [event_op("Delivery: Dec 28-Jan 3", "--12-28", "--01-03")], received="2026-12-20")
    assert (only(store).data["start"], only(store).data["end"]) == ("2026-12-28", "2027-01-03")


def test_a_day_already_gone_this_year_is_next_years(env):
    _, _, store = env
    apply(env, [event_op("Delivery: Jan 3", "--01-03")])
    assert only(store).data["start"] == "2027-01-03"


def test_a_date_the_input_says_already_happened_takes_the_latest_day_before_it(env):
    _, _, store = env
    apply(env, [event_op("Delivered Oct 25", "--10-25", past=True)])
    assert only(store).data["start"] == "2026-10-25"


def test_the_year_comes_from_the_day_the_mail_came_not_the_day_it_is_read(env):
    ws, cfg, store = env
    mailed = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    set_responder(lambda task: json.dumps({"ops": [event_op("Delivery: Dec 28-Jan 3", "--12-28", "--01-03")]}))
    handed = hand_in(ws, store, note="", pasted="Delivery: Dec 28-Jan 3", now=mailed)
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=datetime(2027, 2, 1, tzinfo=UTC))
    assert (only(store).data["start"], only(store).data["end"]) == ("2026-12-28", "2027-01-03")


def test_a_persons_own_edit_with_no_year_takes_the_year_from_their_own_today(env):
    ws, _, _ = env
    # 23:30 UTC on 28 October is already the 29th in Auckland, so the 28th has gone and is next year's.
    cfg = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "Pacific/Auckland"})
    store = Store(ws.db_path, cfg=cfg, clock=lambda: "2026-10-28T23:30:00+00:00")
    try:
        cs_id = apply_as_person(
            store, cfg, [event_op("Delivery on Oct 28", "--10-28")], "Added", note="Delivery on Oct 28"
        )
        assert statuses(store, cs_id) == ["applied"]
        assert only(store).data["start"] == "2027-10-28"
    finally:
        store.close()


def test_an_action_due_date_and_a_fact_day_with_no_year_are_given_one(env):
    _, _, store = env
    person = fixture_records(DEMO_B, "person")[0]["id"]
    quote = "Pay the deposit by Nov 3 and the lease ends Dec 1"
    cs_id = apply(
        env,
        [
            {
                "op": "action.add",
                "text": "Pay the deposit",
                "owners": [person],
                "due": "--11-03",
                "evidence": {"quote": quote},
            },
            {
                "op": "fact",
                "text": "The lease ends",
                "on": "--12-01",
                "on_kind": "expiry",
                "evidence": {"quote": quote},
            },
        ],
    )
    ops = store.read().get("changeset", cs_id).data["ops"]
    # The rules then propose a reminder for the dated fact, which waits for the person: only the first two ops count.
    assert [(o["status"], o.get("reason")) for o in ops[:2]] == [("applied", None), ("applied", None)]
    assert store.read().list("action")[-1].data["due"] == "2026-11-03"
    assert store.read().list("fact")[-1].data["on"] == "2026-12-01"


def test_a_month_and_day_that_is_not_a_real_day_is_unreadable(env):
    _, _, store = env
    with pytest.raises(ValueError):
        CHANGESET.validate_python(
            {"ops": [event_op("Delivery: Feb 30", "--02-30")]}, context={"op_models": store.plugins.ops}
        )


# ---- a delivery is one entry ---------------------------------------------------------------------------------------


def test_a_delivery_entry_carries_its_tracking_number_and_carrier(env):
    _, _, store = env
    apply(
        env, [delivery_op("Shipped, tracking TRK000123456", "--10-30", "--11-05", tracking=TRACKING_A, carrier=CARRIER)]
    )
    assert only(store).data["delivery"] == {
        "order": ORDER_A,
        "tracking": TRACKING_A,
        "carrier": CARRIER,
        "status": "on_its_way",
        "dated": True,
    }


def test_a_delivery_with_no_date_sits_on_the_day_the_mail_came_and_is_not_dated(env):
    _, _, store = env
    cs_id = apply(
        env, [delivery_op("Order shipped, tracking number ready", tracking=TRACKING_A)], received="2026-10-27"
    )
    assert statuses(store, cs_id) == ["applied"]
    entry = only(store)
    assert (entry.data["start"], entry.data["end"]) == ("2026-10-27", None)
    assert entry.data["delivery"]["dated"] is False


def test_an_event_with_no_date_and_no_delivery_is_unreadable(env):
    _, _, store = env
    with pytest.raises(ValueError):
        CHANGESET.validate_python({"ops": [event_op("Delivery soon")]}, context={"op_models": store.plugins.ops})
    with pytest.raises(ValueError):
        CHANGESET.validate_python(
            {"ops": [delivery_op("Delivery soon", end="2026-11-05")]}, context={"op_models": store.plugins.ops}
        )


def test_a_later_mail_with_the_same_order_number_moves_the_same_entry(env):
    _, _, store = env
    apply(env, [delivery_op("Delivery: Oct 30-Nov 5", "--10-30", "--11-05")])
    first = only(store).id
    cs_id = apply(env, [delivery_op("Now arriving Nov 2", "--11-02", carrier=CARRIER)], received="2026-10-31")
    assert statuses(store, cs_id) == ["applied"]
    entry = only(store)
    assert entry.id == first
    assert (entry.data["start"], entry.data["end"]) == ("2026-11-02", None)
    assert entry.data["delivery"]["carrier"] == CARRIER


def test_a_later_mail_with_the_same_tracking_number_moves_the_same_entry(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30", "--11-05", tracking=TRACKING_A)])
    first = only(store).id
    apply(env, [delivery_op("Out for delivery", "--11-01", order=None, tracking=TRACKING_A, status="out_for_delivery")])
    entry = only(store)
    assert entry.id == first
    assert entry.data["start"] == "2026-11-01"
    assert entry.data["delivery"]["order"] == ORDER_A  # what the later mail leaves out stays
    assert entry.data["delivery"]["status"] == "out_for_delivery"


def test_matching_ignores_capitals_and_spaces_around_a_number(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30", tracking=TRACKING_A)])
    apply(env, [delivery_op("Moved", "--10-31", order=None, tracking=f"  {TRACKING_A.lower()} ")])
    assert len(entries(store)) == 1
    assert only(store).data["start"] == "2026-10-31"


def test_a_status_only_moves_forward(env):
    _, _, store = env
    apply(env, [delivery_op("Out for delivery", "--10-30", status="out_for_delivery")])
    apply(env, [delivery_op("Shipped", "--11-04", status="on_its_way")])
    assert only(store).data["delivery"]["status"] == "out_for_delivery"
    apply(env, [delivery_op("Delivered", "--10-30", status="arrived", past=True)])
    apply(env, [delivery_op("Out for delivery", "--11-04", status="out_for_delivery")])
    assert only(store).data["delivery"]["status"] == "arrived"


def test_an_older_mail_read_late_leaves_the_dates_alone(env):
    _, _, store = env
    apply(env, [delivery_op("Out for delivery", "--10-30", status="out_for_delivery")])
    apply(env, [delivery_op("Delivery: Nov 8-Nov 12", "--11-08", "--11-12")], received="2026-10-29")
    assert (only(store).data["start"], only(store).data["end"]) == ("2026-10-30", None)


def test_a_new_day_replaces_the_old_window_whole(env):
    _, _, store = env
    apply(env, [delivery_op("Delivery: Oct 30-Nov 5", "--10-30", "--11-05")])
    apply(env, [delivery_op("Now Nov 3", "--11-03")])
    assert (only(store).data["start"], only(store).data["end"]) == ("2026-11-03", None)


def test_an_undated_delivery_then_a_dated_one_then_arrived_are_one_entry(env):
    _, _, store = env
    apply(env, [delivery_op("Order shipped", tracking=TRACKING_A)], received="2026-10-27")
    entry = only(store)
    assert entry.data["delivery"]["dated"] is False
    apply(
        env, [delivery_op("Delivery: Oct 30-Nov 5", "--10-30", "--11-05", tracking=TRACKING_A)], received="2026-10-28"
    )
    dated = only(store)
    assert dated.id == entry.id
    assert (dated.data["start"], dated.data["end"]) == ("2026-10-30", "2026-11-05")
    assert dated.data["delivery"]["dated"] is True
    apply(env, [delivery_op("Delivered today", status="arrived", tracking=TRACKING_A)], received="2026-11-02")
    arrived = only(store)
    assert arrived.id == entry.id
    assert arrived.data["delivery"]["status"] == "arrived"
    assert (arrived.data["start"], arrived.data["end"]) == ("2026-10-30", "2026-11-05")  # no date given: dates stay


def test_an_arrival_with_no_date_puts_an_undated_entry_on_the_day_it_came(env):
    _, _, store = env
    apply(env, [delivery_op("Order shipped")], received="2026-10-27")
    apply(env, [delivery_op("Delivered", status="arrived")], received="2026-11-02")
    entry = only(store)
    assert (entry.data["start"], entry.data["end"]) == ("2026-11-02", None)
    assert entry.data["delivery"]["status"] == "arrived"
    assert entry.data["delivery"]["dated"] is True


def test_undoing_a_merge_restores_the_entry_exactly(env):
    _, _, store = env
    apply(env, [delivery_op("Delivery: Oct 30-Nov 5", "--10-30", "--11-05", tracking=TRACKING_A)])
    before = only(store)
    cs_id = apply(
        env, [delivery_op("Delivered Nov 2", "--11-02", status="arrived", carrier=CARRIER)], received="2026-11-02"
    )
    assert only(store).data != before.data
    report = undo_changeset(store, cs_id)
    assert report.restored == [0]
    after = only(store)
    assert after.id == before.id and after.data == before.data


def test_two_different_orders_make_two_entries(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30", order=ORDER_A, tracking=TRACKING_A)])
    apply(env, [delivery_op("Shipped", "--10-31", order=ORDER_B, tracking=TRACKING_B)])
    assert sorted(e.data["delivery"]["order"] for e in entries(store)) == sorted([ORDER_A, ORDER_B])


def test_one_order_with_two_tracking_numbers_is_two_parcels_and_two_entries(env):
    _, _, store = env
    apply(env, [delivery_op("First parcel shipped", "--10-30", tracking=TRACKING_A)])
    apply(env, [delivery_op("Second parcel shipped", "--10-31", tracking=TRACKING_B)])
    assert sorted(e.data["delivery"]["tracking"] for e in entries(store)) == sorted([TRACKING_A, TRACKING_B])
    # A mail with the order number alone has no tracking number to tell them apart, so it joins the first.
    apply(env, [delivery_op("Order update", "--11-02")])
    assert len(entries(store)) == 2
    assert entries(store)[0].data["start"] == "2026-11-02"


def test_an_order_match_merges_when_the_entry_has_no_tracking_number_yet(env):
    _, _, store = env
    apply(env, [delivery_op("Order shipped")])
    apply(env, [delivery_op("Tracking ready", "--10-30", tracking=TRACKING_A)])
    assert len(entries(store)) == 1
    assert only(store).data["delivery"]["tracking"] == TRACKING_A


def test_a_called_off_order_stays_called_off_when_a_later_mail_names_it(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30")])
    with store.transaction() as tx:
        cur = tx.get("event", only(store).id)
        tx.update("event", cur.id, {"cancelled": True}, _ENGINE, read_version=cur.version)
    cs_id = apply(env, [delivery_op("Refund issued for the order", "--11-02")])
    assert statuses(store, cs_id) == ["applied"]
    entry = only(store)  # no second, live entry
    assert entry.data["cancelled"] is True
    assert entry.data["start"] == "2026-10-30"


def test_a_called_off_order_that_ships_after_all_gets_a_new_entry_not_swallowed(env):
    _, _, store = env
    apply(env, [delivery_op("Order placed", "--10-30")], received="2026-10-28")
    with store.transaction() as tx:
        cur = tx.get("event", only(store).id)
        tx.update("event", cur.id, {"cancelled": True}, _ENGINE, read_version=cur.version)
    apply(env, [delivery_op("Shipped after all", "--11-04", tracking=TRACKING_A)], received="2026-11-01")
    live = [e for e in entries(store) if not e.data.get("cancelled")]
    assert len(entries(store)) == 2 and len(live) == 1
    assert live[0].data["delivery"]["tracking"] == TRACKING_A and live[0].data["start"] == "2026-11-04"


def test_an_older_mail_about_a_called_off_order_leaves_it_called_off(env):
    _, _, store = env
    apply(env, [delivery_op("Order placed", "--10-30")], received="2026-11-01")
    with store.transaction() as tx:
        cur = tx.get("event", only(store).id)
        tx.update("event", cur.id, {"cancelled": True}, _ENGINE, read_version=cur.version)
    apply(env, [delivery_op("Shipped", "--11-04", tracking=TRACKING_A)], received="2026-10-28")
    assert len(entries(store)) == 1 and only(store).data["cancelled"] is True


def test_a_called_off_entry_does_not_hide_a_live_one_for_the_same_order(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30", tracking=TRACKING_A)])
    apply(env, [delivery_op("Shipped again", "--11-02", tracking=TRACKING_B)])
    first, second = entries(store)
    with store.transaction() as tx:
        tx.update("event", first.id, {"cancelled": True}, _ENGINE, read_version=first.version)
    apply(env, [delivery_op("Now Nov 4", "--11-04", order=None, tracking=TRACKING_B)])
    assert {e.id: e.data["start"] for e in entries(store)}[second.id] == "2026-11-04"


def test_a_delivery_with_neither_number_is_always_a_new_entry(env):
    _, _, store = env
    apply(env, [delivery_op("Shipped", "--10-30", order=None, carrier=CARRIER)])
    apply(env, [delivery_op("Shipped", "--10-31", order=None, carrier=CARRIER)])
    assert len(entries(store)) == 2


def test_the_event_with_a_delivery_is_still_a_data_op_that_needs_its_quote(env):
    _, cfg, store = env
    cs = CHANGESET.validate_python(
        {"ops": [delivery_op("Words that are not in the mail", "--10-30")]}, context={"op_models": store.plugins.ops}
    )
    ctx = Context(
        store, cfg, People(store, cfg), ("event.add",), Inputs("REQ-1", None, "Shipped", "Shipped", "untrusted")
    )
    assert [p.check for p in check(cs, ctx) if p.severity == "refuse"] == ["evidence"]
    assert store.plugins.tiers["event.add"] == "data"


# ---- what the screens read -----------------------------------------------------------------------------------------

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)


def test_a_dated_delivery_is_on_its_days_and_an_undated_one_is_on_none(env):
    _, cfg, store = env
    apply(env, [delivery_op("Delivery: Oct 30-Nov 1", "--10-30", "--11-01", tracking=TRACKING_A, carrier=CARRIER)])
    apply(env, [delivery_op("Order shipped", order=ORDER_B)])
    items = today.agenda(store, cfg, NOW, through=date(2026, 11, 2))
    assert [(i.days[0], i.delivery["carrier"]) for i in items] == [(date(2026, 10, 30), CARRIER)]
    assert items[0].days == [date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)]
    listed = today.agenda(store, cfg, NOW, through=date(2026, 11, 2), undated=True)
    assert [i.days for i in listed] == [[date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)], []]
    assert listed[1].delivery["order"] == ORDER_B and listed[1].delivery["dated"] is False
    # The schedule's days read only what is on a day (the workspace's own to-dos with a day stand on them too).
    days = schedule.schedule(store, cfg, NOW, date(2026, 10, 28), 6)
    assert [e.item.delivery["carrier"] for d in days for e in d.all_day + d.timed if e.kind != "due"] == [CARRIER] * 3


def test_the_agenda_route_carries_the_delivery(env):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws, cfg, store = env
    soon = date.today() + timedelta(days=1)
    window = (soon.isoformat(), (soon + timedelta(days=1)).isoformat())
    apply(env, [delivery_op("Delivery in two days", *window, tracking=TRACKING_A, carrier=CARRIER)])
    apply(env, [delivery_op("Order shipped", order=ORDER_B)])
    client = TestClient(create_app(ws, cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    found = client.get(cfg.server.base_path.rstrip("/") + "/api/today/agenda").json()
    deliveries = {i["delivery"]["order"]: i for i in found if i.get("delivery")}
    assert deliveries[ORDER_A]["delivery"] == {
        "order": ORDER_A,
        "carrier": CARRIER,
        "track": f"{WEB}tracking.example.com/track?number={TRACKING_A}",
        "status": "on_its_way",
        "dated": True,
    }
    assert json.dumps(found).count(TRACKING_A) == 1, "the number is only inside the carrier's page address"
    assert deliveries[ORDER_B]["days"] == [] and deliveries[ORDER_B]["delivery"]["dated"] is False


LONG_NUMBER = "92341234567890123456"


def long_digits(text: str) -> bool:
    import re

    return re.search(r"\d{12,}", text) is not None


def test_words_the_assistant_wrote_with_a_tracking_number_never_show_it_on_a_screen(env):
    """S-0571: a title that repeats the number is cleaned when it is kept, and an entry kept earlier with the number in
    its title shows without it on the agenda, the schedule and the record's name; the number stays in the details."""
    from engine import record_page
    from engine.record_page import display_name

    _, cfg, store = env
    first = apply(env, [delivery_op("Delivery: Oct 30", "--10-30", tracking=LONG_NUMBER, carrier=CARRIER)])
    assert first
    entry = next(e for e in store.read().list("event") if e.data.get("delivery"))
    with store.transaction() as tx:  # an entry kept before the cleaning: its words hold the number
        tx.update(
            "event", entry.id, {"title": f"{CARRIER} · Tracking {LONG_NUMBER}"}, _ENGINE, read_version=entry.version
        )
    held = store.read().get("event", entry.id).data
    assert LONG_NUMBER in held["title"] and held["delivery"]["tracking"] == LONG_NUMBER
    shown = [i.title for i in today.agenda(store, cfg, NOW, through=date(2026, 11, 2))]
    shown += [
        e.item.title for d in schedule.schedule(store, cfg, NOW, date(2026, 10, 28), 6) for e in d.all_day + d.timed
    ]
    shown.append(display_name(held))
    page = record_page.page(store, "event", entry.id, pm=None, cfg=cfg)
    shown += [str(d["value"]) for d in page["details"] if d["field"] == "title"]
    assert shown and not any(long_digits(t) or "Tracking" in t for t in shown), shown
    assert shown[0] == CARRIER


def test_a_title_written_with_the_number_is_kept_without_it(env):
    _, _, store = env
    op = delivery_op("Delivery: Oct 30", "--10-30", tracking=LONG_NUMBER, carrier=CARRIER, order=ORDER_B)
    op["title"] = f"USPS · Tracking {LONG_NUMBER}"
    apply(env, [op])
    entry = next(e for e in store.read().list("event") if e.data.get("delivery"))
    assert entry.data["title"] == "USPS" and entry.data["delivery"]["tracking"] == LONG_NUMBER


def test_the_prompt_that_writes_a_deliverys_title_says_to_leave_the_number_out():
    from pathlib import Path

    text = (Path(__file__).parent.parent / "engine" / "prompts" / "notes.md").read_text(encoding="utf-8")
    assert "never with a tracking number" in text


# ---- the evaluation scorer -----------------------------------------------------------------------------------------


def test_the_scorer_compares_the_delivery_a_case_states_and_only_that(env):
    from engine.evaluate import _op_matches

    _, _, store = env
    cs_id = apply(env, [delivery_op("Shipped", "--10-30", tracking=TRACKING_A, carrier=CARRIER)])
    outcome = store.read().get("changeset", cs_id).data["ops"][0]

    def met(**delivery) -> bool:
        return _op_matches({"op": "event.add", "delivery": delivery}, outcome, store)

    assert met(tracking=f" {TRACKING_A.lower()} ", carrier=CARRIER, order=ORDER_A, status="on_its_way", dated=True)
    assert met()
    assert _op_matches({"op": "event.add"}, outcome, store)
    assert not met(tracking=TRACKING_B)
    assert not met(carrier="Another Carrier")
    assert not met(status="arrived")
    assert not met(dated=False)
    # An entry with no delivery cannot meet an expected one.
    plain = apply(env, [event_op("Meeting on Nov 9", "--11-09")])
    assert not _op_matches(
        {"op": "event.add", "delivery": {"order": ORDER_A}}, store.read().get("changeset", plain).data["ops"][0], store
    )


# ---- the carrier's tracking page, never the number as text (S-0521) -------------------------------------------------


def test_a_delivery_the_screens_read_has_the_carriers_page_and_never_the_tracking_number_as_a_value(env):
    _, cfg, store = env
    apply(env, [delivery_op("Shipped", "--10-30", tracking="TRK 0001/2", carrier="EXAMPLE freight ltd")])
    apply(env, [delivery_op("Other", "--10-31", tracking=TRACKING_B, carrier="A Carrier Nobody Listed", order=ORDER_B)])
    apply(env, [delivery_op("No carrier", "--11-01", tracking="TRK777", order="ORD-1")])
    by_order = {
        (i.delivery["order"] or "none"): i.delivery for i in today.agenda(store, cfg, NOW, through=date(2026, 11, 2))
    }
    shown = list(by_order.values())
    assert all("tracking" not in d for d in shown)
    tracks = sorted(d["track"] or "" for d in shown)
    assert tracks == ["", "", f"{WEB}tracking.example.com/track?number=TRK0001%2F2"]


def test_a_workspaces_own_carrier_page_is_used_and_one_that_is_not_a_plain_web_address_is_refused(env):
    from engine import delivery_tracking
    from engine.config.schema import CarrierPage

    _, cfg, _ = env
    cfg.ui.today.delivery_carriers_extra = [
        CarrierPage(id="mine", words=["Quick", "Van"], page="t.example.com/{number}")
    ]
    assert delivery_tracking.page_for(cfg, "The Quick Van Co", " 123 ") == f"{WEB}t.example.com/123"
    assert delivery_tracking.page_for(cfg, "Slow Van", "123") is None
    assert delivery_tracking.page_for(cfg, "Quick Van", None) is None
    for bad in (f"{WEB}t.example.com/{{number}}", "t.example.com/nonumber", "/{number}", "nodot/{number}"):
        with pytest.raises(ValueError):
            CarrierPage(id="x", words=["x"], page=bad)


# ---- two parcels, a cancelled one, the newest day (S-1282) ---------------------------------------------------------

SHOP_ONE, SHOP_TWO = "orders@shop-one.example", "orders@shop-two.example"


def test_two_shops_with_the_same_order_number_are_two_deliveries(env):
    _, _, store = env
    # A short number two shops may both count to.
    apply(env, [delivery_op("Order shipped", "--10-30", order="1024")], sender=SHOP_ONE)
    first = only(store)
    apply(env, [delivery_op("Order shipped", "--11-03", order="1024", carrier=CARRIER)], sender=SHOP_TWO)
    assert len(entries(store)) == 2
    kept = store.read().get("event", first.id)
    assert kept.data["source"] == first.data["source"] and kept.data["start"] == "2026-10-30"


def test_a_long_order_number_from_the_shop_and_its_shipper_is_one_delivery(env):
    _, _, store = env
    long_order = "112-4471209-8830215"
    apply(env, [delivery_op("Order placed", "--10-30", order=long_order)], sender=SHOP_ONE)
    apply(env, [delivery_op("Your parcel is on its way", "--11-02", order=long_order)], sender=SHOP_TWO)
    assert len(entries(store)) == 1
    assert only(store).data["start"] == "2026-11-02"


def test_one_shops_sending_addresses_are_the_same_shop(env):
    _, _, store = env
    apply(env, [delivery_op("Order shipped", "--10-30")], sender=SHOP_ONE)
    apply(env, [delivery_op("Now Nov 2", "--11-02")], sender="shipping@news.shop-one.example")
    assert len(entries(store)) == 1
    assert only(store).data["start"] == "2026-11-02"


def test_a_mail_with_no_known_sender_still_joins_the_order(env):
    _, _, store = env
    apply(env, [delivery_op("Order shipped", "--10-30")], sender=SHOP_ONE)
    apply(env, [delivery_op("Now Nov 2", "--11-02")])
    assert len(entries(store)) == 1


def test_two_sides_with_the_same_order_number_are_two_deliveries(env):
    from engine.config.schema import SideEntry

    _, cfg, store = env
    cfg.workspace.project.sides = [SideEntry(project="PRJ-1", kind="business")]
    personal, work = "PRJ-2", "PRJ-1"
    apply(env, [delivery_op("Order shipped", "--10-30", tracking=TRACKING_A)], project=personal)
    first = only(store)
    apply(env, [delivery_op("Order shipped", "--11-03", tracking=TRACKING_A)], project=work)
    assert len(entries(store)) == 2
    assert store.read().get("event", first.id).data["start"] == "2026-10-30"
    apply(env, [delivery_op("Order shipped", "--11-04", order=None)], project=work)  # no number at all: its own
    assert len(entries(store)) == 3


def test_a_day_a_newer_mail_only_said_again_is_not_moved_by_one_between_them(env):
    """S-2974"""
    _, _, store = env
    apply(env, [delivery_op("Arriving Nov 2", "--11-02")], received="2026-10-28")
    apply(env, [delivery_op("Still Nov 2", "--11-02")], received="2026-11-01")
    apply(env, [delivery_op("Now Nov 6", "--11-06")], received="2026-10-30")
    assert only(store).data["start"] == "2026-11-02"


def test_what_the_person_took_off_a_delivery_comes_back_only_with_a_question_that_names_it(env):
    """S-2974"""
    _, cfg, store = env
    given = {"carrier": CARRIER, "tracking": TRACKING_A}
    words = f"parcel {TRACKING_A} with {CARRIER}"
    apply(env, [delivery_op(f"Shipped: {words}", "--11-02", **given)], received="2026-10-28")
    entry = only(store)
    fields = {"delivery": {**entry.data["delivery"], "carrier": None, "tracking": None}}
    step = {"op": "record.edit", "record": {"kind": "event", "id": entry.id}, "fields": fields}
    apply_as_person(store, cfg, [{**step, "read_version": entry.version}], "Neither is right")
    again = delivery_op(f"Out for delivery: {words}", "--11-02", status="out_for_delivery", **given)
    cs_id = apply(env, [again], received="2026-11-02")
    assert statuses(store, cs_id) == ["held"] and only(store).data["delivery"]["tracking"] is None
    op = store.read().get("changeset", cs_id).data["ops"][0]["op"]
    asked = held_steps.delivery(store.read(), cfg, op, entry.id)
    said = [(c["step"], c.get("value")) for c in (asked, *asked["comes_with"])]
    assert said == [
        ("delivery_tracking", TRACKING_A[-6:]),
        ("delivery_carrier", CARRIER),
        ("delivery_out", None),
    ]


def test_a_yes_to_out_for_delivery_names_the_number_that_comes_with_it(env):
    """S-2974: an entry that never had a number gets one only with the question saying so."""
    _, cfg, store = env
    apply(env, [delivery_op("Shipped", "--11-02")])
    parcel = {"order": ORDER_A, "tracking": TRACKING_A, "status": "out_for_delivery"}
    asked = held_steps.delivery(store.read(), cfg, {"delivery": parcel, "start": "2026-11-02"}, only(store).id)
    assert asked["step"] == "delivery_out"
    assert [(c["step"], c["value"]) for c in asked["comes_with"]] == [("delivery_tracking", TRACKING_A[-6:])]


def test_a_mail_received_earlier_never_overwrites_a_newer_day(env):
    _, _, store = env
    apply(env, [delivery_op("Delayed, now arriving Friday", "--11-06", carrier="Late Freight")], received="2026-11-02")
    apply(
        env, [delivery_op("Arriving Tuesday", "--11-03", carrier=CARRIER, tracking=TRACKING_A)], received="2026-10-30"
    )
    entry = only(store)
    assert (entry.data["start"], entry.data["end"]) == ("2026-11-06", None)
    assert entry.data["delivery"]["carrier"] == "Late Freight"  # the older mail's carrier does not replace it
    assert entry.data["delivery"]["tracking"] == TRACKING_A  # what the entry lacked is filled in
    # The entry's source stays the newest mail, so a mail between the two is still judged against the newest.
    newest = store.read().get("source", entry.data["source"])
    assert newest.data["received_at"].startswith("2026-11-02")
    apply(env, [delivery_op("Arriving Wednesday", "--11-04", carrier=CARRIER)], received="2026-11-01")
    assert only(store).data["start"] == "2026-11-06"


def test_a_mail_behind_in_status_does_not_replace_the_carrier_or_tracking_number(env):
    _, _, store = env
    apply(
        env,
        [delivery_op("Out for delivery", "--10-30", status="out_for_delivery", tracking=TRACKING_A, carrier=CARRIER)],
    )
    apply(env, [delivery_op("Shipped", "--11-04", carrier="Other Freight")], received="2026-10-29")
    entry = only(store)
    assert entry.data["delivery"]["tracking"] == TRACKING_A and entry.data["delivery"]["carrier"] == CARRIER


def test_a_parcel_delivered_on_a_day_read_in_january_is_the_past_day(env):
    _, _, store = env
    apply(env, [delivery_op("Delivered December 30", "--12-30", status="arrived")], received="2027-01-02")
    assert only(store).data["start"] == "2026-12-30"


# ---- the person pastes the tracking number (S-1264) ----------------------------------------------------------------


@pytest.fixture
def api(tmp_path):
    from fastapi.testclient import TestClient

    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, "deliveries-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(
        app, headers={"Authorization": "Bearer deliveries-token"}, base_url=f"http://127.0.0.1:{cfg.server.port}"
    ) as client:
        client.store = app.state.store
        yield client


def _undated_delivery(store, by: WriteContext = _ENGINE) -> Any:
    with store.transaction() as tx:
        return tx.create(
            "event",
            {
                "title": "Shop delivery",
                "start": "2026-10-28",
                "delivery": {"order": ORDER_A, "status": "on_its_way", "dated": False},
            },
            by,
        )


def _paste(api, entry, **delivery):
    fresh = api.store.read().get("event", entry.id)
    return api.post(
        "/api/records/edit",
        json={
            "kind": "event",
            "id": entry.id,
            "fields": {"delivery": {**fresh.data["delivery"], **delivery}},
            "read_version": fresh.version,
        },
    )


def test_a_pasted_tracking_number_is_saved_trimmed_with_its_carrier_worked_out_and_can_be_undone(api):
    entry = _undated_delivery(api.store)
    done = _paste(api, entry, tracking="  1Z999AA10123456784 \n", carrier=None)
    assert done.status_code == 200, done.text
    delivery = api.store.read().get("event", entry.id).data["delivery"]
    assert delivery["tracking"] == "1Z999AA10123456784"
    assert delivery["carrier"] == "UPS"
    assert delivery["order"] == ORDER_A and delivery["dated"] is False
    from engine.dispatcher import undo_changeset

    undo_changeset(api.store, done.json()["changeset"])
    assert api.store.read().get("event", entry.id).data["delivery"]["tracking"] is None


def test_a_number_that_fits_no_carrier_is_kept_and_leaves_the_carrier_to_pick(api):
    entry = _undated_delivery(api.store)
    assert _paste(api, entry, tracking=f" {TRACKING_A} ", carrier=None).status_code == 200
    delivery = api.store.read().get("event", entry.id).data["delivery"]
    assert delivery["tracking"] == TRACKING_A and delivery["carrier"] is None


def test_a_carrier_the_person_picked_is_never_replaced_by_the_numbers_shape(api):
    entry = _undated_delivery(api.store)
    assert _paste(api, entry, tracking="1Z999AA10123456784", carrier="Example Freight").status_code == 200
    assert api.store.read().get("event", entry.id).data["delivery"]["carrier"] == "Example Freight"


def test_a_carrier_the_person_cleared_beside_the_same_number_stays_cleared(api):
    entry = _undated_delivery(api.store)
    assert _paste(api, entry, tracking="1Z999AA10123456784", carrier=None).status_code == 200
    assert api.store.read().get("event", entry.id).data["delivery"]["carrier"] == "UPS"
    # The guess was wrong, so the person clears it: the same number must not bring the guess back.
    assert _paste(api, entry, carrier=None).status_code == 200
    assert api.store.read().get("event", entry.id).data["delivery"]["carrier"] is None


def test_a_received_time_kept_without_a_zone_reads_as_utc_and_compares_with_others(api):
    from datetime import UTC, datetime

    from engine import delivery_origin

    with api.store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "kind": "mail",
                "title": "A shop note",
                "content_hash": "h1",
                "trust": "untrusted",
                "received_at": "2026-10-28T09:00:00",
            },
            _ENGINE,
        )
    found = delivery_origin.received_at(api.store.read(), source.id)
    assert found == datetime(2026, 10, 28, 9, tzinfo=UTC)
    assert found < datetime(2026, 10, 29, tzinfo=UTC)  # never raises against a time with its zone


def test_a_pasted_number_is_a_correction_the_assistant_learns_from(api):
    entry = _undated_delivery(api.store, WriteContext("assistant", "untrusted", "event.add"))
    before = len(api.store.read().list("signal"))
    assert _paste(api, entry, tracking="1Z999AA10123456784").status_code == 200
    assert len(api.store.read().list("signal")) > before


# ---- the tracking number in the mail's words or in a link address (S-1264) ----------------------------------------

FIXTURES = Path(__file__).parent / "fixtures" / "deliveries"
SHOP_NUMBER = "TRK000777123"
SHOP_ORDER = "LG-55102"


def _read_fixture(env, name: str, quote: str) -> tuple[str, Any]:
    """Hand a fixture mail in and let the stand-in assistant answer as a careful reader would: one delivery with the
    number it found, quoting the words or the link address that hold it. Returns the packet it was given."""
    ws, cfg, store = env
    seen: list[str] = []

    def answer(task):
        seen.append("\n".join([task.stable, task.request]))
        op = delivery_op(quote, "--12-22", "--12-24", order=SHOP_ORDER, tracking=SHOP_NUMBER, carrier=CARRIER)
        return json.dumps({"ops": [op]})

    set_responder(answer)
    handed = hand_in(
        ws,
        store,
        note="",
        pasted=(FIXTURES / name).read_text(encoding="utf-8"),
        now=datetime(2026, 12, 18, 9, tzinfo=UTC),
    )
    process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=datetime(2026, 12, 18, 9, tzinfo=UTC))
    return "\n".join(seen), only(store)


def test_a_number_only_inside_a_tracking_link_reaches_the_reader_and_is_kept_with_the_link_as_evidence(env):
    packet, entry = _read_fixture(
        env,
        "order-update-number-in-link.html",
        f"Track your package ({WEB}tracking.example.com/track?number={SHOP_NUMBER}&ref=lg)",
    )
    assert f"{WEB}tracking.example.com/track?number={SHOP_NUMBER}&ref=lg" in packet  # the address is in the words read
    assert entry.data["delivery"]["tracking"] == SHOP_NUMBER
    assert SHOP_NUMBER in entry.data["evidence"]["quote"]
    assert entry.data["delivery"]["order"] == SHOP_ORDER


def test_a_number_written_in_the_mails_text_is_kept(env):
    packet, entry = _read_fixture(env, "order-update-number-in-text.txt", f"Tracking number: {SHOP_NUMBER}")
    assert f"Tracking number: {SHOP_NUMBER}" in packet
    assert entry.data["delivery"]["tracking"] == SHOP_NUMBER


def test_the_notes_prompt_says_where_a_tracking_number_may_be_and_never_to_guess_one():
    prompt = (Path(__file__).parent.parent / "engine" / "prompts" / "notes.md").read_text(encoding="utf-8")
    assert (
        "inside a link address" in prompt
        and "never take a number from a link that only goes to a sign-in" in prompt.lower()
    )


def test_the_carriers_a_person_can_pick_are_listed_once_each(api):
    found = api.get("/api/delivery-carriers").json()["carriers"]
    assert "UPS" in found and len(found) == len({c.casefold() for c in found})
    assert "United Parcel Service" not in found
