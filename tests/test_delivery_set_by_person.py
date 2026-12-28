"""A number, a carrier or a day the person set on a delivery stays theirs, and everything else about the parcel goes on
coming from the shop and the carrier (S-2908)."""

from __future__ import annotations

from typing import Any

import pytest

from engine import held_ask
from engine.ai.adapters.stub import set_responder
from engine.applier import Context, Inputs, apply_as_person, apply_changeset, release
from engine.dispatcher import undo_changeset
from engine.names import People
from tests.test_deliveries import (
    _ENGINE,
    CARRIER,
    CHANGESET,
    ORDER_A,
    TRACKING_A,
    TRACKING_B,
    apply,
    delivery_op,
    env,
    mail,
    only,
    statuses,
)
from tests.test_delivery_arrival import DAY, NAME, STATES, answer, make_env, pages, run

__all__ = ["env", "pages"]


def by_hand(store, cfg, **delivery: Any) -> str:
    """The person's own edit of the one delivery, on its page: `start` moves it, the rest is the parcel's details."""
    entry = only(store)
    start = delivery.pop("start", None)
    fields: dict[str, Any] = {"delivery": {**entry.data["delivery"], **delivery}} if delivery else {}
    if start:
        fields |= {"start": start}
    edit = {"op": "record.edit", "record": {"kind": "event", "id": entry.id}, "fields": fields}
    return apply_as_person(store, cfg, [{**edit, "read_version": entry.version}], "Changed on screen")


def question(env, cs_id: str) -> dict[str, Any]:
    _, cfg, store = env
    [outcome] = [o for o in store.read().get("changeset", cs_id).data["ops"] if o["status"] == "held"]
    return held_ask.of_outcome(store.read(), People(store, cfg), outcome, cfg=cfg)


@pytest.fixture
def numbered(env):
    """A delivery a mail made, with no day, whose number and carrier the person added on its page."""
    _, cfg, store = env
    apply(env, [delivery_op("Your order is on its way", title="Corner shop delivery")])
    by_hand(store, cfg, tracking=TRACKING_A, carrier=CARRIER)
    return env


# ---- what goes on by itself ------------------------------------------------------------------------------------------


def test_the_shops_next_mail_moves_the_day_and_the_state_of_a_parcel_whose_number_the_person_added(numbered):
    _, _, store = numbered
    first = apply(numbered, [delivery_op("Arriving October 30", "2026-10-30")], received="2026-10-29")
    assert statuses(store, first) == ["applied"]
    assert only(store).data["start"] == "2026-10-30"
    out = apply(numbered, [delivery_op("Out for delivery", status="out_for_delivery")], received="2026-10-30")
    assert statuses(store, out) == ["applied"]
    kept = only(store).data["delivery"]
    assert (kept["status"], kept["tracking"], kept["carrier"]) == ("out_for_delivery", TRACKING_A, CARRIER)


def test_the_number_added_then_the_shops_mail_then_the_carriers_page_all_reach_the_one_delivery(tmp_path, pages):
    ws, cfg, store = env3 = make_env(tmp_path)
    try:
        apply(env3, [delivery_op("Your order is on its way")])
        by_hand(store, cfg, tracking=TRACKING_A, carrier=NAME)
        mail = apply(env3, [delivery_op("It has left our warehouse", carrier=NAME)], received="2026-10-29")
        assert statuses(store, mail) == ["applied"] and only(store).data["delivery"]["dated"] is False
        set_responder(answer(STATES))
        [reading] = run(ws, cfg, store)
        assert statuses(store, store.read().get("request", reading.id).data["changeset"]) == ["applied"]
        entry = only(store)
        assert entry.data["start"] == DAY and entry.data["delivery"]["tracking"] == TRACKING_A
    finally:
        set_responder(None)
        store.close()


def test_a_number_or_a_carrier_written_another_way_is_no_change(numbered):
    _, _, store = numbered
    spaced = f" {TRACKING_A[:4]} {TRACKING_A[4:].lower()} "
    done = apply(
        numbered,
        [delivery_op("Arriving October 30", "2026-10-30", tracking=spaced, carrier=CARRIER.upper())],
        received="2026-10-29",
    )
    assert statuses(store, done) == ["applied"]
    kept = only(store).data
    assert kept["start"] == "2026-10-30"
    assert (kept["delivery"]["tracking"], kept["delivery"]["carrier"]) == (TRACKING_A, CARRIER)


# ---- what is still asked ---------------------------------------------------------------------------------------------


def test_another_number_asks_and_changes_nothing_until_the_yes(numbered):
    _, cfg, store = numbered
    before = only(store)
    cs_id = apply(
        numbered,
        [delivery_op("Arriving October 30", "2026-10-30", tracking=TRACKING_B, status="out_for_delivery")],
        received="2026-10-29",
    )
    assert statuses(store, cs_id) == ["held"]
    assert only(store).version == before.version  # one delivery still, as the person left it
    asked = question(numbered, cs_id)
    assert (asked["step"], asked["value"], asked["from_value"]) == (
        "delivery_tracking",
        TRACKING_B[-6:],
        TRACKING_A[-6:],
    )
    assert (asked["item"], asked["record"]) == ("Corner shop delivery", before.id)
    assert [c["step"] for c in asked["comes_with"]] == ["event_move", "delivery_out"]
    assert TRACKING_B not in str(asked)  # the whole number is on the delivery's own page only
    release(store, cfg, cs_id, 0)
    kept = only(store).data
    assert (kept["start"], kept["delivery"]["tracking"]) == ("2026-10-30", TRACKING_B)


def test_another_carrier_asks_and_one_the_person_cleared_is_not_filled_again_without_asking(numbered):
    _, cfg, store = numbered
    other = apply(numbered, [delivery_op("With Sample Parcels", carrier="Sample Parcels")], received="2026-10-29")
    assert statuses(store, other) == ["held"]
    asked = question(numbered, other)
    assert (asked["step"], asked["value"], asked["from_value"]) == ("delivery_carrier", "Sample Parcels", CARRIER)
    by_hand(store, cfg, carrier=None)
    again = apply(numbered, [delivery_op("With Example Freight", carrier=CARRIER)], received="2026-10-30")
    assert statuses(store, again) == ["held"] and only(store).data["delivery"]["carrier"] is None


def test_a_carrier_the_person_set_twice_stays_theirs_when_the_second_is_undone(numbered):
    _, cfg, store = numbered
    undo_changeset(store, by_hand(store, cfg, carrier="Parish Couriers"))
    assert only(store).data["delivery"]["carrier"] == CARRIER
    other = apply(numbered, [delivery_op("With Sample Parcels", carrier="Sample Parcels")], received="2026-10-29")
    assert statuses(store, other) == ["held"] and only(store).data["delivery"]["carrier"] == CARRIER


def test_mail_the_person_sent_that_names_another_carrier_than_they_set_later_asks(numbered):
    """What the person sent is theirs, except where they set the carrier by hand after it."""
    _, cfg, store = numbered
    request, source = mail(store, "2026-10-29")
    with store.transaction() as tx:
        found = tx.get("source", source)
        watched = {"source": "sent", "key": "k", "change": "new", "by_you": True}
        tx.update("source", source, {"watched": watched}, _ENGINE, read_version=found.version)
    words = "With Sample Parcels"
    cs = CHANGESET.validate_python(
        {"ops": [delivery_op(words, carrier="Sample Parcels")]}, context={"op_models": store.plugins.ops}
    )
    inputs = Inputs(request, source, words, "", "untrusted")
    cs_id = apply_changeset(cs, [], Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs), run=None)
    assert statuses(store, cs_id) == ["held"] and only(store).data["delivery"]["carrier"] == CARRIER


def test_a_day_the_person_set_is_asked_as_a_move_and_never_as_something_to_add(env):
    _, cfg, store = env
    apply(env, [delivery_op("Arriving October 30", "2026-10-30")])
    by_hand(store, cfg, start="2026-10-31")
    cs_id = apply(env, [delivery_op("Now arriving November 2", "2026-11-02")], received="2026-10-29")
    assert statuses(store, cs_id) == ["held"] and only(store).data["start"] == "2026-10-31"
    asked = question(env, cs_id)
    assert (asked["step"], asked["value"], asked["from_value"]) == ("event_move", "2026-11-02", "2026-10-31")
    # The state alone is no word about the day, so it goes on.
    out = apply(env, [delivery_op("Out for delivery", status="out_for_delivery")], received="2026-10-30")
    assert statuses(store, out) == ["applied"] and only(store).data["start"] == "2026-10-31"


def test_the_day_a_parcel_stood_on_said_by_the_person_is_theirs(env):
    """A parcel with no day stands on the day its mail came; saying it comes that very day changes no date."""
    _, cfg, store = env
    apply(env, [delivery_op("Your order is on its way")])
    by_hand(store, cfg, dated=True)
    cs_id = apply(env, [delivery_op("Arriving October 30", "2026-10-30")], received="2026-10-29")
    assert statuses(store, cs_id) == ["held"]


def test_a_state_the_person_took_back_is_asked_about(numbered):
    _, _, store = numbered
    arrived = apply(numbered, [delivery_op("It was delivered", status="arrived")], received="2026-10-29")
    undo_changeset(store, arrived)
    again = apply(numbered, [delivery_op("It was delivered today", status="arrived")], received="2026-10-30")
    assert statuses(store, again) == ["held"]
    assert question(numbered, again)["step"] == "delivery_arrived"


def test_a_number_the_person_added_and_undid_is_nobodys_again(env):
    _, cfg, store = env
    apply(env, [delivery_op("Your order is on its way")])
    undo_changeset(store, by_hand(store, cfg, tracking=TRACKING_A))
    cs_id = apply(env, [delivery_op("It is on its way", tracking=TRACKING_B)], received="2026-10-29")
    assert statuses(store, cs_id) == ["applied"] and only(store).data["delivery"]["tracking"] == TRACKING_B


def test_a_number_from_the_mails_only_is_replaced_and_a_second_parcel_of_one_order_is_its_own(env):
    """Nothing the person set: two numbers of one order are two parcels, as before."""
    _, _, store = env
    apply(env, [delivery_op("First parcel", tracking=TRACKING_A)])
    apply(env, [delivery_op("Second parcel", tracking=TRACKING_B)], received="2026-10-29")
    assert len(store.read().list("event")) == 2
    assert {e.data["delivery"]["order"] for e in store.read().list("event")} == {ORDER_A}
