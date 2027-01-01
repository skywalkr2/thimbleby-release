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


CLOSE = {"op": "action.close"}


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


@pytest.mark.parametrize(
    "text, mail",
    [
        ("Call the hall on 0161 496 0000 about the deposit", "The deposit came in, receipt 2026101401."),
        ("Call the hall on 555-010-4477 about the deposit", "The deposit came in, confirmation 900112233."),
        ("Pay the Harbor Power bill, account 40021877", "Your bill is paid, confirmation 900112233."),
    ],
)
def test_a_phone_or_account_number_on_a_to_do_is_no_order(env, text, mail):
    """S-3103"""
    mine = todo(env, text)
    asked, done = read(env, mail, [news(mine, mail, mail)])
    assert len(asked) == 1 and [o["status"] for o in done["ops"]] == ["applied"], done["ops"]


def test_a_step_that_names_no_number_is_judged_by_the_order_the_message_gives(env):
    """S-3103: "Your package is here" says nothing of which, and the message does."""
    mine = todo(env)
    asked, done = read(env, ARRIVED, [news(mine, "The package has arrived.", "Your package is here")])
    assert len(asked) == 2 and OTHER in asked[1]
    assert [o["status"] for o in done["ops"]] == ["held"]


def test_a_message_that_also_gives_the_to_dos_own_number_is_about_it(env):
    """S-3103: the line quoted names only the parcel, and the message names the to-do's order above it."""
    order, parcel_number = "114-5550001-7770001", "1Z999AA10123456784"
    mine = todo(env, f"Track the Glass Orchard parcel, order {order}")
    line = f"Your parcel {parcel_number} leaves the depot today."
    asked, done = read(env, f"Order {order}\n\n{line}", [news(mine, line, line)])
    assert len(asked) == 1 and [o["status"] for o in done["ops"]] == ["applied"], done["ops"]


@pytest.mark.parametrize(
    "said, held",
    [
        ("Your order 1002 from Glass Orchard is delayed.", True),
        ("Your order 1001 from Glass Orchard is delayed.", False),
        ("Order no. 1001, invoice 5521: your order is delayed.", False),
        ("Invoice 5521 for the delayed vase.", False),
    ],
)
def test_a_short_order_number_speaks_against_news_only_when_it_is_another_order(env, said, held):
    """S-3103: another number of the same kind; an invoice beside an order is no second order."""
    mine = todo(env, "Find order 1001 from Glass Orchard")
    _, done = read(env, said, [news(mine, said, said)])
    assert [o["status"] for o in done["ops"]] == ["held" if held else "applied"], done["ops"]


@pytest.mark.parametrize(
    "step",
    [
        {"op": "action.hold", "waiting_for": f"the carrier, order {OTHER}"},
        {"op": "record.set", "kind": "action", "field": "notes", "value": f"Order {OTHER} has arrived."},
    ],
    ids=["a pause", "a note"],
)
def test_a_pause_and_a_note_on_a_to_do_are_checked_as_its_news_is(env, step):
    """S-3103"""
    mine = todo(env)
    asked, done = read(env, ARRIVED, [{**step, "id": mine, "evidence": {"quote": f"Order number: {OTHER}"}}])
    assert len(asked) >= 2 and "Is it about the same order?" in asked[1]
    assert [o["status"] for o in done["ops"]] == ["held"] and OTHER not in heard(env, mine)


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


MY_ORDER = "27-10482-55310"


@pytest.mark.parametrize(
    "mail, said, held",
    [
        ("Order {mine}: we sent your refund. Your refund reference is 55108842.", "Refund sent, ref 55108842.", False),
        ("Order {mine}. Your invoice 7741200938 is paid.", "Invoice 7741200938 is paid.", False),
        ("Your order {mine} (tracking 5520884103376619024417) left.", "Parcel 5520884103376619024417 left.", False),
        ("Your purchase {mine} left. Confirmation 900112233.", "It left, confirmation 900112233.", False),
        ("Order {other}: your refund reference is 55108842.", "Refund sent, ref 55108842.", True),
        ("Order {other}: we sent your refund.\n\nYour other orders: order {mine}", "The shop sent the refund.", True),
        ("Order {mine}: we sent your refund.\n\nYour other orders: order {other}", "The shop sent the refund.", False),
    ],
)
def test_a_second_number_beside_the_to_dos_own_order_is_no_other_order(env, mail, said, held):
    """S-3190: and a step that leaves the number out is about the order beside the words it quotes."""
    mine = todo(env, f"Get the refund for the lamp, order {MY_ORDER}")
    text = mail.format(mine=MY_ORDER, other=OTHER)
    quote = next(line for line in text.split("\n") if line).split(": ")[-1].split("). ")[-1]
    asked, done = read(env, text, [news(mine, said, quote)])
    assert [o["status"] for o in done["ops"]] == ["held" if held else "applied"], done["ops"]
    assert len(asked) == (2 if held else 1)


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


LAMP, RUG = "27-10482-55310", "31-60917-20846"
CHASE = f"Chase the Shelfmark lamp, order {LAMP}"


def tied(env, mine: str, first: str = "", heard_since: str = "") -> None:
    """The mail a to-do was made from, and one added to it as news."""
    ws, cfg, store = env
    source = lambda said: store.read().get("request", hand_in(ws, store, pasted=said, cfg=cfg).request).data["source"]  # noqa: E731
    fields = {"source": source(first)} if first else {}
    if heard_since:
        fields["news"] = [{"on": "2026-12-23", "text": "They look into it.", "source": source(heard_since)}]
    with store.transaction() as tx:
        at = tx.get("action", mine).version
        tx.update("action", mine, fields, WriteContext("engine", "trusted", "test"), read_version=at)


@pytest.mark.parametrize("step", ["action.news", "action.close"])
@pytest.mark.parametrize(
    "text, first, heard_since",
    [
        (CHASE, "", f"Your orders {LAMP} and {RUG} are being looked into."),
        (f"Chase the Shelfmark lamp {LAMP}", "", f"Your orders {LAMP} and {RUG} are being looked into."),
        (CHASE, f"Your orders {LAMP} and {RUG} are being looked into.", ""),
        (
            f"Get the lamp delivered or refunded, case {CASE}",
            f"Case {CASE} for order number {LAMP} is open.",
            f"Case {CASE}: we look into order number {LAMP}. Your other order: {RUG}, tracking {MINE}.",
        ),
    ],
    ids=["heard since", "a number no word leads", "the mail it was made from", "the to-do names the case"],
)
def test_a_mail_that_names_two_orders_does_not_vouch_for_the_other_one(env, text, first, heard_since, step):
    """News of the rug never closes the to-do about the lamp, nor is added to it, by its order or by its parcel."""
    mine = todo(env, text)
    tied(env, mine, first, heard_since)
    for said in (f"Lamp order {RUG} was delivered today.", f"Order {RUG}, parcel {MINE}, was delivered today."):
        op = news(mine, said, said) if step == "action.news" else {**CLOSE, "id": mine, "evidence": {"quote": said}}
        _, done = read(env, said, [op])
        assert [o["status"] for o in done["ops"]] == ["held"], said
        assert "Is it about the same order?" in done["ops"][0]["reason"]
    assert env[2].read().get("action", mine).data["status"] == "open"


def test_an_order_and_its_own_tracking_number_heard_since_are_still_one_parcel(env):
    mine = todo(env, CHASE)
    tied(env, mine, heard_since=f"Order {LAMP} is on its way. Tracking number: {MINE}")
    with env[2].transaction() as tx:
        delivery = {"status": "arrived", "order": LAMP, "tracking": MINE}
        entry = {"title": "Corner shop delivery", "start": "2026-12-21", "delivery": delivery}
        tx.create("event", entry, WriteContext("engine", "trusted", "test"))
    said = f"The lamp, parcel {MINE}, was delivered today."
    asked, done = read(env, said, [news(mine, said, said)])
    assert (len(asked), [o["status"] for o in done["ops"]]) == (1, ["applied"]), done["ops"]


@pytest.mark.parametrize(
    "first, heard_since, held",
    [
        ("", "", True),
        (f" about the parcel of order {LAMP}", "", False),
        ("", f"The parcel is that of order {LAMP}.", False),
        (f" about the parcel of order {OTHER}", "", True),
    ],
    ids=["the case names no parcel", "the case names it", "heard since", "the case names another"],
)
def test_news_of_another_parcel_the_same_carrier_brought_is_not_added_to_its_case(env, first, heard_since, held):
    """The carrier brought two; only the one its case is known to be about lands there without a question."""
    mine = todo(env, f"Get the Tristate Post concern (service request {REQUEST}) settled")
    tied(env, mine, f"Your inquiry is Service Request # {REQUEST}{first}. Tristate Post", heard_since)
    with env[2].transaction() as tx:
        for order in (LAMP, OTHER):
            brought = {"status": "arrived", "order": order, "carrier": "Tristate Post"}
            entry = {"title": "Corner shop delivery", "start": "2026-12-21", "delivery": brought}
            tx.create("event", entry, WriteContext("engine", "trusted", "test"))
    said = f"You didn't receive the lamp. Request ID: {CASE}. Order number: {LAMP}"
    _, done = read(env, said, [news(mine, f"The shop opened request {CASE} for the lamp.", "receive the lamp")])
    assert [o["status"] for o in done["ops"]] == (["held"] if held else ["applied"])


CLAIM = "88112233"


@pytest.mark.parametrize(
    "sender, claims, held",
    [
        ("help@wallet.example.net", ["We opened case {c} about your $45.00 purchase from Fernwood Supplies."], True),
        ("help@wallet.example.net", ["We opened case {c} about your purchase from Fernwood Supplies."], True),
        ("help@wallet.example.net", ["We opened case {c} about your $106.00 purchase."], False),
        ("help@carrier.example.net", ["Tristate Post: we look into case {c}."], False),
        ("help@ferry.example.net", ["Ferro Freight: we look into case {c}."], True),
        (
            "help@wallet.example.net",
            ["We opened case {c} about your $106.00 purchase.", "Case {c} was given to a colleague."],
            False,
        ),
    ],
    ids=["another amount", "no amount", "its amount", "its carrier", "another carrier", "heard before"],
)
def test_another_companys_case_is_added_only_when_something_ties_it_to_the_to_do(tmp_path, sender, claims, held):
    from tests.test_older_news import Mailbox, asks

    box = Mailbox(tmp_path)
    try:
        first = f"You didn't receive your lamp, $106.00. Order number: {LAMP}. Case {CASE}."
        text = f"Get the lamp delivered or refunded, case {CASE}"
        add = asks(first, op="action.add", text=text, owners=[box.me])
        (made,) = box.reads("k0", 90, first, add, sender="cases@shop.example.org")
        mine = made["records"][0]["id"]
        with box.store.transaction() as tx:
            brought = {"status": "arrived", "order": LAMP, "carrier": "Tristate Post"}
            entry = {"title": "Corner shop delivery", "start": "2026-12-21", "delivery": brought}
            tx.create("event", entry, WriteContext("engine", "trusted", "test"))
        for at, claim in enumerate(claims):
            said = claim.format(c=CLAIM)
            op = asks(said, op="action.news", id=mine, text=said)
            (last,) = box.reads(f"c{at}", 40 - at, said, op, sender=sender, subject=f"Your case {CLAIM}")
        assert last["status"] == ("held" if held else "applied"), last["reason"]
        assert not held or "Is it about the same order?" in last["reason"]
        assert held is (CLAIM not in str(box.get(mine).get("news")))
    finally:
        box.store.close()


@pytest.mark.parametrize(
    "text, said, about_it",
    [
        (f"Return the rug, order {LAMP}", f"The lamp in order {LAMP} was canceled.", False),
        (f"Return the rug, order {LAMP}", f"1 lamp, order {LAMP}: canceled.", False),
        ("Choose a broadband plan", "Your broadband renewal was canceled.", False),
        (f"Return the rug, order {LAMP}", f"Your order {LAMP} was canceled.", True),
        (f"Return the rug, order {LAMP}", f"The rug in order {LAMP} was canceled.", True),
        ("Choose a broadband plan", "The broadband plan was canceled.", True),
    ],
)
def test_a_line_that_calls_off_something_else_drops_no_to_do_without_a_question(env, text, said, about_it):
    """Words the person pasted drop nothing without a yes; a line about something else is doubted for that as well."""
    mine = todo(env, text)
    drop = {"op": "action.drop", "id": mine, "reason": "It was canceled", "evidence": {"quote": said}}
    _, done = read(env, said, [drop])
    (step,) = done["ops"]
    doubts = {p["check"] for p in step["problems"] if p["severity"] == "hold"}
    assert step["status"] == "held" and (doubts == {"pasted-ending"}) is about_it, step["problems"]
    assert env[2].read().get("action", mine).data["status"] == "open"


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


@pytest.mark.parametrize(
    "text, said, asked",
    [
        # News of something else by its own short number, letter or kind.
        ("Pay invoice 4471", "Invoice 4482 was paid.", True),
        ("Get the sofa refunded, case 6182045573", "Your rug order B was delivered today.", True),
        ("Send order no. 47 back", "Order no. 48 was received, all done.", True),
        # The same thing.
        ("Pay invoice 4471", "Invoice 4471 was paid.", False),
        ("Pay invoice 4471", "Invoice #4471 was paid.", False),
    ],
)
def test_a_to_do_is_never_closed_by_news_that_names_something_else_without_a_question(env, text, said, asked):
    """S-3267"""
    mine = todo(env, text)
    close = {**CLOSE, "id": mine, "evidence": {"quote": said}}
    rounds, done = read(env, said, [close])
    assert [o["status"] for o in done["ops"]] == (["held"] if asked else ["applied"]), done["ops"]
    assert env[2].read().get("action", mine).data["status"] == ("open" if asked else "done")
    assert (len(rounds) > 1) is asked  # sent back first


def test_a_close_that_names_the_order_of_the_to_dos_own_message_still_goes_through():
    """S-3267"""
    words = ["order", "case"]
    step = ["Order 5512 was refunded."]
    assert order_numbers.another_matter("Chase case 7781", step, words, "Case 7781, about order 5512.", step) is None
    both = ["Order 5512 was refunded. That ends case 7781."]
    assert order_numbers.another_matter("Chase case 7781", step, words, "", both) is None
    assert order_numbers.another_matter("Chase case 7781", step, words, "", step) == ("Order 5512", "case 7781")


@pytest.mark.parametrize(
    "said",
    ["Invoice INV-4471 was paid.", "Invoice 0004471 was paid.", "Invoice 4471 of 12/24/2026 was paid."],
)
def test_one_number_the_way_another_system_writes_it_closes_the_to_do(env, said):
    """S-3274"""
    mine = todo(env, "Pay invoice 4471")
    _, done = read(env, said, [{**CLOSE, "id": mine, "evidence": {"quote": said}}])
    assert [o["status"] for o in done["ops"]] == ["applied"], done["ops"]


@pytest.mark.parametrize(
    "first, said",
    [
        ("Case 6182045573 is open. Your other open order B is on its way.", "Lamp order B was delivered today."),
        ("Case 6182045573 is open. Order no. 47: the sofa. Order no. 48: a lamp.", "Order no. 48 was delivered."),
    ],
)
def test_the_mail_a_to_do_was_made_from_does_not_vouch_for_another_order_it_lists(env, first, said):
    """S-3273: the to-do is about the sofa's case, and the mail it came from also names the lamp's order."""
    mine = todo(env, "Get the sofa refunded, case 6182045573")
    tied(env, mine, first)
    _, done = read(env, said, [{**CLOSE, "id": mine, "evidence": {"quote": said}}])
    assert [o["status"] for o in done["ops"]] == ["held"]
    assert env[2].read().get("action", mine).data["status"] == "open"


@pytest.mark.parametrize(
    "text, said",
    [
        ("Pay invoice 4471", "We received your payment, thank you."),
        ("Pay the printer", "Invoice 4482 was paid."),
        ("Get the sofa refunded, case 6182045573", "In order I placed today, all was refunded in 2026."),
        ("Get the sofa refunded, case 6182045573", "Your order 2026 was refunded."),
        ("Pay invoice 4471", "Your order 25 came."),
    ],
)
def test_words_that_name_nothing_of_their_own_raise_no_question(text, said):
    """S-3267"""
    assert order_numbers.another_matter(text, [said], ["order", "case", "invoice"], "", [said]) is None
