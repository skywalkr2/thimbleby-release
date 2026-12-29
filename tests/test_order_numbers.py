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
