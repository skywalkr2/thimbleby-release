"""An order, tracking or case number says which order a message is about (S-2943, S-2959): news of one parcel never
lands on another's to-do, and a delivery keeps only numbers its mail writes. Shops and numbers here are invented; the AI
is the stub."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine import delivery_tracking, order_numbers
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go

NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
WEB = "https" + "://"
MINE, CASE = "9334611047400032500009", "5390000164"
OTHER = "01-15600-83009"
TODO = f"Find the missing parcel: the package (tracking {MINE}) never came. Close case {CASE} once it does"
ARRIVED = f"Your package is here. Now for the good part!\n\nThe Glass Orchard\nOrder number: {OTHER}\n"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def read(env, text: str, *rounds: list[dict]) -> tuple[list[str], dict]:
    """Hand a message in and let the assistant answer, one list of steps for each time it is asked (the last one again
    after that): what it was sent, and the change."""
    ws, cfg, store = env
    asked: list[str] = []

    def respond(task):
        asked.append("\n".join(str(v) for v in vars(task).values()))
        ops = rounds[min(len(asked), len(rounds)) - 1]
        return json.dumps({"summary": "Read the message.", "ops": ops})

    set_responder(respond)
    handed = hand_in(ws, store, pasted=text, cfg=cfg)
    done = process(ws, store, cfg, Router(cfg, store, env={}), handed.request, now=NOW)
    return asked, store.read().get("changeset", done).data


def todo(env, text: str = TODO) -> str:
    """A to-do the assistant made earlier."""
    _, cfg, store = env
    with store.transaction() as tx:
        fields = {"text": text, "owners": [{"person": cfg.workspace.user.person}], "status": "open"}
        return tx.create("action", fields, WriteContext("engine", "trusted", "test")).id


def news(to: str, text: str, quote: str) -> dict:
    return {"op": "action.news", "id": to, "text": text, "evidence": {"quote": quote}}


def heard(env, todo_id: str) -> str:
    return json.dumps(env[2].read().get("action", todo_id).data, default=str)


@pytest.mark.parametrize("step", ["action.news", "action.close"])
def test_a_message_that_names_another_order_is_sent_back_and_then_asked_about_never_added(env, step):
    mine = todo(env)
    op = news(
        mine, f"The Glass Orchard package has arrived (order {OTHER}); the case can close.", "Your package is here"
    )
    if step == "action.close":
        op = {
            "op": step,
            "id": mine,
            "evidence": {
                "quote": f"Your package is here. Now for the good part!\n\nThe Glass Orchard\nOrder number: {OTHER}"
            },
        }
    asked, done = read(env, ARRIVED, [op])
    assert len(asked) == 2 and OTHER in asked[1] and "Is it about the same order?" in asked[1]
    assert [o["status"] for o in done["ops"]] == ["held"]
    assert "Is it about the same order?" in done["ops"][0]["reason"]
    kept = env[2].read().get("action", mine).data
    assert kept["status"] == "open" and OTHER not in heard(env, mine)


def test_the_assistant_that_leaves_it_out_once_it_is_sent_back_leaves_the_to_do_as_it_was(env):
    mine = todo(env)
    before = env[2].read().get("action", mine).version
    _, done = read(env, ARRIVED, [news(mine, f"It has arrived (order {OTHER}).", "Your package is here")], [])
    assert done["ops"] == [] and env[2].read().get("action", mine).version == before


@pytest.mark.parametrize(
    "mail, said",
    [
        (f"Your parcel {MINE} is delayed by a day.", f"Parcel {MINE} is delayed by a day."),
        ("Your parcel 9334 6110 4740 0032 5000 09 is delayed.", "Parcel 9334 6110 4740 0032 5000 09 is delayed."),
        (
            f"We looked at your case {CASE}: the seller has until Tuesday.",
            f"In case {CASE} the seller has until Tuesday.",
        ),
        ("We are still looking for your parcel.", "The carrier is still looking for the parcel."),
        ("Your parcel is delayed until 2026-12-30.", "The parcel is delayed until 2026-12-30."),
    ],
)
def test_news_that_names_one_of_the_to_dos_numbers_or_none_is_added_at_once(env, mail, said):
    mine = todo(env)
    asked, done = read(env, mail, [news(mine, said, mail)])
    assert len(asked) == 1 and [o["status"] for o in done["ops"]] == ["applied"], done["ops"]


def test_a_to_do_with_no_number_of_its_own_takes_news_as_before(env):
    mine = todo(env, "Look for the missing package")
    asked, done = read(env, ARRIVED, [news(mine, f"The package has arrived (order {OTHER}).", "Your package is here")])
    assert len(asked) == 1 and [o["status"] for o in done["ops"]] == ["applied"]


def parcel(**numbers) -> dict:
    return {
        "op": "event.add",
        "title": "Corner shop delivery: The Glass Orchard",
        "start": "2026-12-30",
        "delivery": {"status": "on_its_way", **numbers},
        "evidence": {"quote": "Arriving December 30"},
    }


SHIPPED = (
    f"Your order has shipped. Arriving December 30\n\nOrder number: {OTHER}\n"
    f"Track your package ({WEB}carrier.example.com/go?trk{MINE}&x=1)\n"
)


def test_a_number_copied_wrong_is_sent_back_and_the_right_one_is_kept(env):
    asked, _ = read(env, SHIPPED, [parcel(order="01-1560-83009")], [parcel(order=OTHER)])
    assert len(asked) == 2 and "01-1560-83009" in asked[1] and "digit for digit" in asked[1]
    (entry,) = [e for e in env[2].read().list("event") if e.data.get("delivery")]
    assert entry.data["delivery"]["order"] == OTHER


def test_a_number_that_stands_nowhere_is_left_out_and_the_parcel_is_kept(env):
    _, done = read(env, SHIPPED, [parcel(order="01-15600-83019", tracking=MINE)])
    (entry,) = [e for e in env[2].read().list("event") if e.data.get("delivery")]
    assert entry.data["delivery"].get("order") is None
    assert entry.data["delivery"]["tracking"] == MINE  # inside a link address counts
    assert [o["status"] for o in done["ops"]] == ["applied"]


def test_a_number_is_kept_the_way_the_mail_writes_it(env):
    asked, _ = read(env, SHIPPED, [parcel(order=OTHER.replace("-", ""))])
    assert len(asked) == 1
    (entry,) = [e for e in env[2].read().list("event") if e.data.get("delivery")]
    assert entry.data["delivery"]["order"] == OTHER


def came(**numbers) -> dict:
    return {
        "op": "event.add",
        "title": "Corner shop delivery: The Glass Orchard",
        "delivery": {"status": "arrived", **numbers},
        "evidence": {"quote": "Your package was delivered."},
    }


SPACED = "9334 6110 4740 0032 5000 09"


@pytest.mark.parametrize(
    "first, second, given",
    [
        (MINE, SPACED, MINE),
        (SPACED, MINE, MINE),
        ("9334 6110 4740\n0032 5000 09", MINE, MINE),
        ("GO-1002-7755", "GO 1002 7755", "GO-1002-7755"),
    ],
)
def test_one_number_spelled_two_ways_is_one_parcel(env, first, second, given):
    read(env, f"Arriving December 30. Tracking {first}", [parcel(tracking=given)])
    read(env, f"Your package was delivered. Tracking number {second}", [came(tracking=given)])
    (entry,) = [e for e in env[2].read().list("event") if e.data.get("delivery")]
    assert entry.data["delivery"]["status"] == "arrived"
    assert "\n" not in entry.data["delivery"]["tracking"]


def test_a_mail_with_no_number_may_be_about_a_parcel_on_file(env):
    read(env, SHIPPED, [parcel(order=OTHER, tracking=MINE)])
    asked, _ = read(env, "Your package was delivered. Enjoy it!", [came(tracking=MINE)])
    (entry,) = [e for e in env[2].read().list("event") if e.data.get("delivery")]
    assert len(asked) == 1 and entry.data["delivery"]["status"] == "arrived"


def test_a_number_on_file_is_never_put_on_a_mail_that_names_its_own_order(env):
    read(env, SHIPPED, [parcel(order=OTHER)])
    mail = "Your package was delivered. Order number: 01-15600-83058"
    asked, _ = read(env, mail, [came(order=OTHER)], [came(order="01-15600-83058")])
    assert len(asked) == 2
    held = {
        e.data["delivery"]["order"]: e.data["delivery"]["status"]
        for e in env[2].read().list("event")
        if e.data.get("delivery")
    }
    assert held == {OTHER: "on_its_way", "01-15600-83058": "arrived"}


def test_the_carriers_page_is_opened_with_the_number_in_one_run(env):
    known = next(c for c in delivery_tracking.known(env[1]) if c.page and c.words)
    page = delivery_tracking.page_for(env[1], " ".join(known.words), SPACED)
    assert page is not None and MINE in page


def test_a_number_copied_short_from_a_longer_one_is_not_written():
    assert order_numbers.as_written(MINE[:-1], [f"Tracking {MINE}"], set()) is None


@pytest.mark.parametrize(
    "text, numbers",
    [
        ("order 01-15600-83009 and case 5390000164", ["01-15600-83009", "5390000164"]),
        ("9334 6110 4740 0032 5000 09", ["9334 6110 4740 0032 5000 09"]),
        ("1Z999AA10123456784", ["1Z999AA10123456784"]),
        ("due 2026-12-29 at 14:30, $1,234.56 for 12 34 of them, chapter 2027", []),
    ],
)
def test_only_long_numbers_name_an_order(text, numbers):
    assert list(order_numbers.named(text).values()) == numbers


REQUEST = "40871262"


def told(env, sender: str) -> str:
    """A saved mail from a sender, as the mailbox leaves it; its source's id."""
    _, _, store = env
    with store.transaction() as tx:
        ctx = WriteContext("engine", "untrusted", "test")
        place = {"source": "mail", "key": sender}
        snap = {**place, "title": "A mail", "author": f"Support <{sender}>", "content_hash": "0" * 64}
        tx.create("snapshot", {**snap, "seen_at": NOW.isoformat()}, ctx)
        mail = {
            "kind": "mail",
            "title": "A mail",
            "watched": {**place, "change": "new"},
            "content_hash": "1" * 64,
            "trust": "untrusted",
        }
        return tx.create("source", {**mail, "received_at": NOW.isoformat()}, ctx).id


@pytest.mark.parametrize(
    "sender, wording, asked",
    [
        ("help@carrier.example.com", f"Your inquiry was assigned to Service Request # {REQUEST}.", False),
        ("help@shop.example.org", f"Your inquiry was assigned to Service Request # {REQUEST}.", True),
        ("help@carrier.example.com", f"Order number: {REQUEST} is on its way.", True),
    ],
)
def test_a_carriers_own_request_number_is_no_other_order(env, sender, wording, asked):
    """The shop's own second case, and an order number from anybody, still are."""
    from types import SimpleNamespace

    from engine.applier import _another_companys_references

    _, cfg, store = env
    shop, here = told(env, "cases@shop.example.org"), told(env, sender)
    about = SimpleNamespace(data={"text": TODO, "source": shop})
    ctx = SimpleNamespace(store=store, cfg=cfg, inputs=SimpleNamespace(source=here, texts=lambda: [wording]))
    known = _another_companys_references(store.read(), ctx, about)
    assert (order_numbers.another_order(TODO, [wording], known) is not None) is asked


@pytest.mark.parametrize("named, held", [("27-10482-55310", False), (OTHER, True)])
def test_a_help_desks_ticket_beside_the_to_dos_own_order_is_no_other_order(env, named, held):
    """The mail the to-do came from named the order; its text gives the case alone."""
    ws, cfg, store = env
    first = hand_in(ws, store, pasted=f"Your case {CASE} about order 27-10482-55310 is open.", cfg=cfg)
    mine = todo(env, f"Get the lamp delivered or refunded, case {CASE}")
    with store.transaction() as tx:
        source = {"source": tx.get("request", first.request).data["source"]}
        ctx = WriteContext("engine", "trusted", "test")
        tx.update("action", mine, source, ctx, read_version=tx.get("action", mine).version)
    said = f"Ticket 4-770213386521: a refund for the lamp is on its way. Order {named}."
    _, done = read(env, said, [news(mine, "Ticket 4-770213386521: a refund is on its way.", "a refund for the lamp")])
    assert [o["status"] for o in done["ops"]] == (["held"] if held else ["applied"])


@pytest.mark.parametrize(
    "foot, said",
    [
        ("", f"We sent a refund for the lamp of order {OTHER}."),
        ("Customer number: 70021188", f"We sent a refund for the lamp of order {OTHER}."),
        ("Questions? Call 1-800-555-0199", f"We sent a refund for the lamp of order {OTHER}."),
        (
            "Stop these: https:" + "//shop.example.org/u?bu=43210987654",
            f"We sent a refund for the lamp of order {OTHER}.",
        ),
        ("Customer number: 70021188", "We sent a refund for the lamp, case 6182045999."),
        ("Your other open order: 27-10482-55310", f"We sent a refund for the lamp of order {OTHER}."),
        ("Your other open order: 27-10482-55310", "We sent a refund for the lamp (31-60917-20846)."),
    ],
)
def test_what_stands_at_the_foot_of_a_shops_every_mail_ties_nothing_to_a_to_do(env, foot, said):
    """Two mails of one shop share a customer number, a phone number or a link; neither that nor the to-do's own order
    listed beside it makes news of another order, or an ending, this to-do's."""
    ws, cfg, store = env
    first = f"You didn't receive your lamp. Order number: 27-10482-55310. Request ID: {CASE}\n{foot}"
    source = store.read().get("request", hand_in(ws, store, pasted=first, cfg=cfg).request).data["source"]
    mine = todo(env, f"Get the lamp from the shop delivered or refunded, case {CASE}")
    with store.transaction() as tx:
        at = tx.get("action", mine).version
        tx.update("action", mine, {"source": source}, WriteContext("engine", "trusted", "test"), read_version=at)
    close = {"op": "action.close", "id": mine, "evidence": {"quote": said}}
    _, done = read(env, f"{said} Your lamp refund is $106.00.\n{foot}", [news(mine, said, said), close])
    assert [o["status"] for o in done["ops"]] == ["held", "held"]
    assert store.read().get("action", mine).data["status"] == "open"


@pytest.mark.parametrize(
    "order, carrier, held",
    [
        ("27-10482-55310", "Tristate Post", False),
        (OTHER, "Tristate Post", True),
        ("27-10482-55310", "Ferro Freight", True),
    ],
)
def test_the_shops_report_lands_on_the_carriers_case_only_when_that_carrier_brought_the_parcel(
    env, order, carrier, held
):
    """The carrier's request came first and names no parcel; the calendar knows who brought the one the shop names."""
    ws, cfg, store = env
    first = hand_in(ws, store, pasted=f"Your inquiry is Service Request # {REQUEST}. Tristate Post", cfg=cfg)
    mine = todo(env, f"Get the Tristate Post concern (service request {REQUEST}) settled")
    ctx = WriteContext("engine", "trusted", "test")
    with store.transaction() as tx:
        source = {"source": tx.get("request", first.request).data["source"]}
        tx.update("action", mine, source, ctx, read_version=tx.get("action", mine).version)
        brought = {"status": "arrived", "order": "27-10482-55310", "carrier": carrier}
        entry = {"title": "Corner shop delivery: the lamp", "start": "2026-12-21", "delivery": brought}
        tx.create("event", entry, ctx)
    said = f"You didn't receive the lamp. Request ID: {CASE}. Order number: {order}"
    _, done = read(env, said, [news(mine, f"The shop opened request {CASE} for the lamp.", "receive the lamp")])
    assert [o["status"] for o in done["ops"]] == (["held"] if held else ["applied"])


@pytest.mark.parametrize(
    "known, held",
    [(f"Request {CASE} about order 27-10482-55310 is open.", False), ("Order 27-10482-55310 is open.", True)],
)
def test_a_tracking_number_is_the_to_dos_order_once_a_message_gave_the_case_and_the_order_together(env, known, held):
    """The to-do names the case, the mail the tracking number; the calendar's delivery holds the order with it."""
    ws, cfg, store = env
    first = hand_in(ws, store, pasted=known, cfg=cfg)
    mine = todo(env, f"Get the lamp delivered or refunded, case {CASE}")
    ctx = WriteContext("engine", "trusted", "test")
    with store.transaction() as tx:
        heard = [{"on": "2026-12-23", "text": "Heard.", "source": tx.get("request", first.request).data["source"]}]
        tx.update("action", mine, {"news": heard}, ctx, read_version=tx.get("action", mine).version)
        delivery = {"status": "arrived", "order": "27-10482-55310", "tracking": MINE}
        tx.create("event", {"title": "Corner shop delivery", "start": "2026-12-21", "delivery": delivery}, ctx)
    said = f"The seller's tracking shows the lamp was delivered. Tracking ID: {MINE}"
    _, done = read(env, said, [news(mine, f"Tracking {MINE} shows it delivered.", "shows the lamp was delivered")])
    assert [o["status"] for o in done["ops"]] == (["held"] if held else ["applied"])


def matter(env) -> tuple[str, str]:
    """A parcel's to-do that heard of the carrier's request, and what the carrier still owes on that request."""
    _, _, store = env
    mine = todo(env, f"Get the lamp delivered or refunded, case {CASE}")
    owed = todo(env, f"Give an update on service request {REQUEST}")
    with store.transaction() as tx:
        said = [{"on": "2026-12-23", "text": f"The carrier opened service request {REQUEST}."}]
        at = tx.get("action", mine).version
        tx.update("action", mine, {"news": said}, WriteContext("engine", "trusted", "test"), read_version=at)
    return mine, owed


def test_closing_a_settled_matter_asks_once_about_what_a_number_ties_to_it(env):
    mine, owed = matter(env)
    quote = "We've sent you a refund"
    close = {"op": "action.close", "id": mine, "evidence": {"quote": quote}}
    drop = {"op": "action.drop", "id": owed, "reason": "The refund settled it", "evidence": {"quote": quote}}
    asked, done = read(env, f"{quote}. Case {CASE}.", [close], [close, drop])
    assert len(asked) == 2 and owed in asked[1] and REQUEST in asked[1]
    assert [(o["op"]["op"], o["status"]) for o in done["ops"]] == [("action.close", "applied"), ("action.drop", "held")]


@pytest.mark.parametrize("carrier, asks", [("Tristate Post", True), ("Ferro Freight", False)])
def test_closing_a_refunded_parcel_asks_about_its_carriers_own_case_which_no_message_tied_to_it(env, carrier, asks):
    ws, cfg, store = env
    first = hand_in(ws, store, pasted=f"Your inquiry is Service Request # {REQUEST}. Tristate Post", cfg=cfg)
    mine = todo(env, "Get the lamp (order 27-10482-55310) delivered or refunded")
    owed = todo(env, f"Get the Tristate Post concern (service request {REQUEST}) settled")
    ctx = WriteContext("engine", "trusted", "test")
    with store.transaction() as tx:
        source = {"source": tx.get("request", first.request).data["source"]}
        tx.update("action", owed, source, ctx, read_version=tx.get("action", owed).version)
        heard = {"news": [{"on": "2026-12-23", "text": "The seller won't help."}]}
        tx.update("action", mine, heard, ctx, read_version=tx.get("action", mine).version)
        brought = {"status": "arrived", "order": "27-10482-55310", "carrier": carrier}
        tx.create("event", {"title": "Corner shop delivery", "start": "2026-12-21", "delivery": brought}, ctx)
    quote = "We've sent you a refund"
    close = {"op": "action.close", "id": mine, "evidence": {"quote": quote}}
    asked, _ = read(env, f"{quote}. Order 27-10482-55310.", [close])
    assert len(asked) == (2 if asks else 1)
    assert not asks or (owed in asked[1] and "which brought the very parcel" in asked[1])


def test_what_goes_on_by_itself_stays_when_the_assistant_says_so_again(env):
    mine, owed = matter(env)
    close = {"op": "action.close", "id": mine, "evidence": {"quote": "We've sent you a refund"}}
    asked, done = read(env, f"We've sent you a refund. Case {CASE}.", [close])
    assert len(asked) == 2 and [o["status"] for o in done["ops"]] == ["applied"]
    assert env[2].read().get("action", owed).data["status"] == "open"


def test_the_next_message_is_told_that_an_ending_is_already_asked(env):
    mine, owed = matter(env)
    drop = {"op": "action.drop", "id": owed, "reason": "Settled", "evidence": {"quote": "service request is settled"}}
    read(env, f"The service request is settled. Request {REQUEST}.", [drop])
    asked, _ = read(env, "We wish you a good day.", [])
    line = next(ln for ln in asked[0].splitlines() if ln.startswith(f"- {owed} "))
    other = next(ln for ln in asked[0].splitlines() if ln.startswith(f"- {mine} "))
    assert "already asked whether it is over" in line and "already asked" not in other


def test_two_messages_that_drop_one_to_do_for_reasons_in_their_own_words_ask_once():
    from engine.held_copies import step_key

    drop = {"op": "action.drop", "id": "ACT-3"}
    assert step_key({**drop, "reason": "The shop refunded it"}) == step_key({**drop, "reason": "The money came back"})
    assert step_key(drop) != step_key({**drop, "id": "ACT-4"})
    assert step_key(drop) == step_key({"op": "action.close", "id": "ACT-3"})  # is it over? one question
    assert step_key(drop) != step_key({"op": "action.hold", "id": "ACT-3", "waiting_for": "the shop"})
