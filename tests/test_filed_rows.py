"""Handled for you says where an item went when it left the "which side" question (S-1290): filed by the assistant's
later reading, moved by the person, or kept by them. Each is one row with the sides it can be moved to, and "That's
wrong" moves it there as the person's own change. Names, ids and words come from the fixtures of
`tests/test_sides.py`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine import filed_rows, filing, sides
from engine.applier import apply_as_person, undo
from engine.storage import WriteContext
from tests import test_sides as shared
from tests.earlier_guesses import as_guessed
from tests.test_filing_api import app, refs  # noqa: F401
from tests.test_filing_unsure import mail_item
from tests.test_same_order import a_fact, facts, mail, read
from tests.test_sides import BUSINESS_ID, NOW, PERSONAL_ID
from tests.test_sides import anytime as anytime

base, env = shared.base, shared.env
SENDER = "pat.marsh@example.com"
ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="test.filed_rows")


def rows(env, now=NOW, side=None):
    _, cfg, store = env
    return {r.id: r for r in filed_rows.rows(store, cfg, now, side)}


def move_by_hand(env, item, project):
    """The person changes an item's project on its own page."""
    _, cfg, store = env
    version = store.read().get("action", item).version
    record = {"kind": "action", "id": item}
    op = {"op": "record.edit", "record": record, "fields": {"project": project}, "read_version": version}
    return apply_as_person(store, cfg, [op], "Moved")


def fact_that_waits(env):
    """A fact the assistant put under Personal with no reason: it waits in the question."""
    text = "The bookshop is closed on Mondays."
    (fact,) = facts(env, read(env, mail("Hours", text), [a_fact(text, PERSONAL_ID)], key="a"))
    as_guessed(env[2], "fact", fact.id)  # as an earlier version left it: nothing says why it is there
    return env[2].read().get("fact", fact.id)


def newer_fact(env, waiting):
    """A later message's fact takes its place, and the assistant files it under the business."""
    text = "The bookshop is closed on Tuesdays."
    ops = [a_fact(text, BUSINESS_ID, supersedes=waiting.id)]
    (fact,) = facts(env, read(env, mail("New hours", text), ops, key="b"))
    return fact


def test_an_item_a_later_reading_filed_says_where_it_went(env):
    _, cfg, store = env
    waiting = fact_that_waits(env)
    assert waiting.id in {i.id for i in filing.waiting(store.read(), cfg)}
    assert rows(env) == {}  # it still waits, so it has not gone anywhere
    newer = newer_fact(env, waiting)
    assert waiting.id not in {i.id for i in filing.waiting(store.read(), cfg)}
    names = sides.side_names(store.read(), cfg)
    (row,) = rows(env).values()
    assert (row.id, row.how, row.where, row.side) == (newer.id, "filed", names[BUSINESS_ID], BUSINESS_ID)
    assert row.title == newer.data["text"] and row.others == ((PERSONAL_ID, names[PERSONAL_ID]),)


def test_an_item_the_person_moved_and_one_they_kept_each_say_so_until_undone(env):
    _, cfg, store = env
    moved, kept = (mail_item(store, SENDER, k, f"Item {k}") for k in ("m1", "m2"))
    done = filing.move(store, cfg, BUSINESS_ID, [("action", moved, None)], NOW, [("action", kept, None)])
    found = rows(env)
    assert (found[moved].how, found[moved].side) == ("moved", BUSINESS_ID)
    assert (found[kept].how, found[kept].side) == ("kept", PERSONAL_ID)
    assert set(rows(env, side=BUSINESS_ID)) == {moved}
    undo(store, done.changeset)
    assert rows(env) == {}  # both wait for an answer again


def test_what_never_waited_and_what_the_person_wrote_are_not_listed(env):
    _, cfg, store = env
    with store.transaction() as tx:
        sure = tx.create(
            "action", {"text": "Sure", "owners": [{"person": shared.ME}], "project": BUSINESS_ID}, ASSISTANT
        ).id
        mine = tx.create(
            "action", {"text": "Mine", "owners": [{"person": shared.ME}], "project": PERSONAL_ID}, shared._PM
        ).id
    move_by_hand(env, sure, PERSONAL_ID)
    move_by_hand(env, mine, BUSINESS_ID)
    assert rows(env) == {}


def test_a_row_goes_once_the_days_handled_for_you_keeps_are_over(env):
    _, cfg, store = env
    item = mail_item(store, SENDER, "m1", "Pick up the order")
    move_by_hand(env, item, BUSINESS_ID)
    today = datetime.now(UTC)
    assert item in rows(env, today)
    assert rows(env, today + timedelta(days=cfg.watch.handled_keep_days + 1)) == {}


def test_thats_wrong_moves_the_item_to_the_side_the_person_names(app):  # noqa: F811
    client, store, side, personal, ids = app
    client.post("/api/filing/move", json={"side": side, "items": refs(ids[:1], store)})
    (row,) = client.get("/api/handled/filed").json()["items"]
    assert (row["id"], row["how"], row["side"]) == (ids[0], "moved", side)
    assert [o["project"] for o in row["others"]] == [personal]
    done = client.post(
        "/api/filing/wrong-side",
        json={"kind": row["kind"], "id": row["id"], "side": personal, "read_version": row["version"]},
    )
    assert done.status_code == 200, done.text
    assert store.read().get("action", ids[0]).data["project"] == personal
