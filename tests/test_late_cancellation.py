"""A delivery whose order was canceled comes off the schedule (S-2799): in whichever order the two mails are read, a day
or a month late, when the shop and the delivery service have different names; and it is told once."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_changeset, check
from engine.dispatcher import process
from engine.storage import WriteContext
from engine.watch import refresh
from tests import test_event_cancel as shared
from tests.test_deleted_booking_cancellation import two_sources
from tests.test_event_cancel import cancel_ops, make_entry, run
from tests.test_set_aside import NOW, mail

cal = shared.cal

SERVICE = "orders@basket.example.com"
ORDERED = "Your Corner Market order arrives today between 2 and 4 PM"
CANCELED = "Your Corner Market order was canceled"
SAYS = "Your Corner Market order was canceled and you were not charged."


class Read:
    """The two mails as the person's mailbox holds them, read when the test says so."""

    def __init__(self, tmp_path, late):
        self.now = NOW + late
        self.confirms = mail("c1", SERVICE, subject=ORDERED, body=ORDERED + ".", hours=6)
        self.cancels = mail("c2", SERVICE, subject=CANCELED, body=SAYS, hours=2)
        self.ws, self.cfg, self.store = two_sources(tmp_path, [], [])
        self.held = []

    def reads(self, item):
        import yaml

        self.held.append(item)
        path = self.ws.config_dir / "watch.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["sources"][0]["settings"]["items"] = self.held
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.cfg = self.ws.config(env={})
        self.now += timedelta(minutes=5)
        refresh(self.ws, self.store, self.cfg, "inbox", self.now)

    def answers(self, *ops):
        """What the one waiting message is read with, and what came of the answer."""
        (request,) = [r.id for r in self.store.read().list("request") if r.data["state"] == "queued"]

        def respond(task):
            self.packet = task.request
            return json.dumps({"summary": "Read it.", "ops": list(ops)})

        set_responder(respond)
        try:
            router = Router(self.cfg, self.store, env={})
            change = process(self.ws, self.store, self.cfg, router, request, now=self.now)
        finally:
            set_responder(None)
        return self.store.read().get("changeset", change).data["ops"]

    @property
    def delivery(self):
        day = datetime.fromisoformat(self.confirms["message"]["received"]).date().isoformat()
        return {
            "op": "event.add",
            "title": "Corner Market delivery: groceries",
            "start": f"{day}T14:00",
            "end": f"{day}T16:00",
            "delivery": {"status": "on_its_way"},
            "evidence": {"quote": ORDERED},
        }


@pytest.fixture(params=[timedelta(days=1), timedelta(days=30)], ids=["a day late", "a month late"])
def late(tmp_path, request):
    made = Read(tmp_path, request.param)
    yield made
    made.store.close()


def test_a_cancellation_read_late_is_shown_the_delivery_and_calls_it_off_once(late):
    late.reads(late.confirms)
    (made,) = late.answers(late.delivery)
    assert made["status"] == "applied", made
    entry = made["records"][0]["id"]
    late.reads(late.cancels)
    fact = {"op": "fact", "text": "A Corner Market order was canceled.", "evidence": {"quote": CANCELED}}
    off = {"op": "event.cancel", "id": entry, "evidence": {"quote": CANCELED}}
    done = late.answers(off, fact)
    assert entry in late.packet and "whose day has gone by" in late.packet
    assert [(o["op"]["op"], o["status"]) for o in done] == [("event.cancel", "applied")]
    after = late.store.read().get("event", entry).data
    assert after["cancelled"] and after["called_off_why"] == CANCELED


def test_a_confirmation_read_after_its_cancellation_is_shown_it(late):
    late.reads(late.cancels)
    late.answers()
    late.reads(late.confirms)
    late.answers()
    assert "may have called off what this message confirms" in late.packet and SAYS in late.packet


def test_mail_that_cancels_nothing_is_shown_neither(late):
    late.reads(late.confirms)
    late.answers(late.delivery)
    late.reads(mail("c3", SERVICE, subject="How was your Corner Market order?", hours=1))
    late.answers()
    assert "gone by" not in late.packet and "called off" not in late.packet


DELIVERY = {"title": "Corner Market delivery: groceries", "delivery": {"status": "on_its_way", "order": "884411223"}}


def test_a_shop_and_a_delivery_service_that_number_the_order_differently_ask_and_never_refuse(cal):
    _, cfg, store, _ = cal
    entry = make_entry(store, **DELIVERY)
    said = "Your order 55667788 from Corner Market was canceled"
    _, outcome, after = run(store, cfg, entry.id, sender="help@market.example.net", quote=said)
    assert outcome["status"] == "held" and not after["cancelled"]
    assert "call it off?" in outcome["reason"]


def test_the_order_number_the_delivery_holds_is_enough(cal):
    _, cfg, store, _ = cal
    entry = make_entry(store, **DELIVERY)
    _, outcome, after = run(store, cfg, entry.id, quote="Your order 884411223 was canceled")
    assert outcome["status"] == "applied" and after["cancelled"]


def test_another_order_of_the_same_sender_is_still_refused(cal):
    _, cfg, store, _ = cal
    entry = make_entry(store, **DELIVERY)
    cs, ctx = cancel_ops(store, cfg, entry.id, quote="Your order 55667788 was canceled")
    assert [p.check for p in check(cs, ctx) if p.severity == "refuse"] == ["targets"]


def test_with_two_deliveries_from_one_sender_and_no_number_one_question_asks(cal):
    _, cfg, store, _ = cal
    plain = {**DELIVERY, "delivery": {"status": "on_its_way"}}
    entry = make_entry(store, **plain)
    make_entry(store, **{**plain, "start": "2030-03-20T15:00:00+00:00"})
    cs, ctx = cancel_ops(store, cfg, entry.id, quote="Your Corner Market order was canceled")
    change = apply_changeset(cs, [], ctx, run=None)
    (outcome,) = store.read().get("changeset", change).data["ops"]
    assert outcome["status"] == "held" and "doesn't say which" in outcome["reason"]


def test_a_message_that_gives_an_orders_number_is_shown_who_brought_the_parcel(cal):
    """A report about an order and the carrier's own case are tied by the delivery both are about (S-3168)."""
    from engine import late_cancellation

    _, _, store, _ = cal
    today = NOW.date()
    gone = {"status": "arrived", "order": "27-10482-55310", "carrier": "Tristate Post", "tracking": "552088410337661"}
    past, ahead = (
        make_entry(store, title="Shelfmark delivery", start=(today + timedelta(days=n)).isoformat(), delivery=gone).id
        for n in (-3, 3)
    )
    said = late_cancellation.deliveries_named(store.read(), store.plugins.cfg, "Order number: 27-10482-55310", today)
    assert past in said and "Tristate Post" in said and "marked delivered" in said
    assert "so it may be about this parcel" not in said
    with store.transaction() as tx:
        owners = [{"person": store.plugins.cfg.workspace.user.person}]
        about = {"text": "Get your Tristate Post concern (service request 40871262) settled", "owners": owners}
        asked = tx.create("action", {**about, "status": "open"}, WriteContext(actor="engine", op="t", trust="trusted"))
    said = late_cancellation.deliveries_named(store.read(), store.plugins.cfg, "Order number: 27-10482-55310", today)
    assert "so it may be about this parcel" in said and asked.id in said
    assert ahead not in said  # the calendar already lists it
    assert late_cancellation.deliveries_named(store.read(), store.plugins.cfg, "Order 31-60917-20846", today) == ""
