"""A declined area stops the interest, not one title (S-1276, design 6.32, "Personal life").

"No, don't suggest this again" is remembered by what the offer held: the senders and threads of its items. A later offer
whose items mostly come from the same senders or threads is not made (the share is `steward.areas.declined_share`), and
the packet names the interest the person turned down so the reading names a broader area at the level of the interest.
The decline shows in Handled for you as one describing learning that "That's wrong" and Undo set aside, and an offer
that merely fell below two standing items frees its name and its items. Names, senders and ids are made up here; the AI
is the stub."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import area_offers, areas, offer_mail, sides
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.dispatcher import undo_changeset
from engine.reversal import UNDONE_REASON
from engine.storage import WriteContext
from tests import test_area_offers as shared
from tests.test_area_offers import NOW, answer, offers, op, personal, run

env = shared.env

_ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="test.area_declined")
AGENT = "listings@example.com"
OTHER = "seeds@example.com"


def mail_todo(store, cfg, text, key, sender=AGENT, name="Someone", **watched) -> str:
    """A to-do under Personal from a watched mail by a sender, the way a read of a mailbox leaves one."""
    with store.transaction() as tx:
        tx.create(
            "snapshot",
            {
                "source": "box",
                "key": key,
                "title": f"Subject {key}",
                "content_hash": key,
                "seen_at": NOW.isoformat(),
                "message": {"sender": f"{name} <{sender}>"},
            },
            _ASSISTANT,
        )
        source = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mail",
                "title": f"Subject {key}",
                "content_hash": key,
                "trust": "untrusted",
                "watched": {"source": "box", "key": key, "change": "new", **watched},
            },
            _ASSISTANT,
        )
        return tx.create(
            "action",
            {
                "text": text,
                "owners": [{"person": cfg.workspace.user.person}],
                "project": personal(cfg),
                "source": source.id,
            },
            _ASSISTANT,
        ).id


def house_items(store, cfg, words=("showing", "Maple", "Oak", "Birch"), sender=AGENT, start=1) -> list[str]:
    return [
        mail_todo(store, cfg, f"Confirm the {w} Street showing for the house", f"{sender}-{start + n}", sender)
        for n, w in enumerate(words)
    ]


def offer_and_decline(env, ids, name="County house search"):
    ws, cfg, store = env
    request = area_offers.queue(store, cfg, NOW)
    set_responder(lambda task: answer([op(name, "Every message is about looking for a house.", ids, store)]))
    run(env, request)
    (made,) = [r for r in store.read().list("area_offer") if r.data["name"] == name]
    return made.id, areas.dismiss(store, cfg, made.id)


def test_a_broader_offer_over_the_same_senders_is_not_made_after_a_decline_but_one_over_other_senders_still_is(env):
    ws, cfg, store = env
    first = house_items(store, cfg)
    declined, _ = offer_and_decline(env, first)
    # New mail from the same sender, in other threads: a broader name over it must not come back.
    later = house_items(store, cfg, words=("Elm", "Pine", "Cedar", "Ash"), start=10)
    request = area_offers.queue(store, cfg, NOW)
    assert request, "the new items are narrowed to and a reading is due"
    set_responder(lambda task: answer([op("Home search", "Messages about a home.", later, store)]))
    run(env, request)
    assert [o["name"] for o in offers(env)] == ["County house search"], "no second offer over the same sender"
    # Other senders are another interest: that offer is made.
    seeds = [
        mail_todo(store, cfg, f"Order the {w} seed packets", f"{OTHER}-{n}", OTHER)
        for n, w in enumerate(("bean", "pea", "kale", "leek"))
    ]
    request = area_offers.queue(store, cfg, NOW)
    set_responder(lambda task: answer([op("Vegetable gardening", "Seeds for the plot.", seeds, store)]))
    run(env, request)
    assert {o["name"] for o in offers(env)} == {"County house search", "Vegetable gardening"}
    assert declined


def test_the_share_decides_and_is_a_setting(env):
    ws, cfg, store = env
    first = house_items(store, cfg)
    offer_and_decline(env, first)
    same = house_items(store, cfg, words=("Elm", "Pine"), start=10)
    other = [
        mail_todo(store, cfg, f"Order the {w} seed packets", f"{OTHER}-{n}", OTHER)
        for n, w in enumerate(("bean", "pea"))
    ]
    view = store.read()
    listed = {i: "action" for i in same + other}

    def area(ids):
        items = [SimpleNamespace(id=i, kind="action") for i in ids]
        return SimpleNamespace(name="Home search", items=items)

    assert area_offers.problems(view, listed, [area(same)], cfg), "all from the declined sender: refused"
    assert not area_offers.problems(view, listed, [area(same[:1] + other)], cfg), "a quarter of it: made"
    tolerant = ws.config(
        env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC", "THIMBLEBY__STEWARD__AREAS__DECLINED_SHARE": "1.0"}
    )
    assert area_offers.problems(view, listed, [area(same)], tolerant), "a share of one is still met by all of them"
    mixed = same + other[:1]
    assert not area_offers.problems(view, listed, [area(mixed)], tolerant), "below the share the setting asks for"
    assert area_offers.problems(view, listed, [area(mixed)], cfg), "at the default (half) it is refused"
    off = ws.config(env={"COCKPIT__WORKSPACE__USER__TIMEZONE": "UTC", "THIMBLEBY__STEWARD__AREAS__DECLINED_SHARE": "0"})
    assert not area_offers.problems(view, listed, [area(same)], off), "zero never refuses on a decline"


def test_the_packet_names_the_interest_turned_down_and_marks_items_from_its_mail(env):
    ws, cfg, store = env
    first = house_items(store, cfg)
    offer_and_decline(env, first)
    house_items(store, cfg, words=("Elm", "Pine", "Cedar", "Ash"), start=10)
    packet = packets.build(ws, store, cfg, area_offers.queue(store, cfg, NOW), NOW.date())
    text = packet.task.request
    turned_down = text.split("# Areas the person turned down")[1].split("# Items filed")[0]
    assert "County house search" in turned_down
    assert text.count("same mail as an area turned down") == 4
    assert "turned down" in packet.task.instructions and "interest" in packet.task.instructions


def test_a_decline_is_one_describing_lesson_that_undo_and_thats_wrong_set_aside(env):
    ws, cfg, store = env
    first = house_items(store, cfg)
    offer_id, change = offer_and_decline(env, first)
    view = store.read()
    offer = view.get("area_offer", offer_id)
    lesson = view.get("lesson", offer.data["lesson"])
    assert lesson.data["status"] == "active" and "County house search" in lesson.data["text"]
    assert "@" not in lesson.data["text"], "a lesson that names an address would grant power"
    (signal,) = [s for s in view.list("signal") if offer_id in s.data.get("refs", [])]
    assert signal.data["learned"] == [lesson.id], "named, so no learning run is asked for it"
    # "That's wrong" on the lesson lifts the wider decline: the same sender may be offered again.
    with store.transaction() as tx:
        cur = tx.get("lesson", lesson.id)
        tx.update(
            "lesson",
            lesson.id,
            {"status": "discarded", "discard_reason": "wrong"},
            _ASSISTANT,
            read_version=cur.version,
        )
    assert area_offers.declined_reach(store.read(), cfg) == []
    # Undo takes the decline back whole, and its lesson with it.
    offer_id2, change2 = offer_and_decline_again(env)
    undo_changeset(store, change2)
    again = store.read()
    assert again.get("area_offer", offer_id2).data["status"] == "offered"
    assert (
        again.get("lesson", again.get("area_offer", offer_id2).data["lesson"]).data["discard_reason"] == UNDONE_REASON
    )


def offer_and_decline_again(env):
    ws, cfg, store = env
    ids = house_items(store, cfg, words=("Fir", "Yew", "Alder", "Larch"), sender="other.agent@example.com", start=30)
    return offer_and_decline(env, ids, name="Second house search")


def test_an_offer_that_fell_below_two_standing_items_frees_its_name_and_its_items(env):
    ws, cfg, store = env
    ids = house_items(store, cfg)
    request = area_offers.queue(store, cfg, NOW)
    set_responder(lambda task: answer([op("County house search", "x", ids, store)]))
    run(env, request)
    health = next(p.id for p in store.read().list("project") if p.id != personal(cfg))
    with store.transaction() as tx:
        for gone in ids[:3]:
            tx.update("action", gone, {"project": health}, _ASSISTANT, read_version=tx.get("action", gone).version)
    assert areas.offers(store.read(), cfg) == [], "the offer lapsed: it is not shown"
    assert "county house search" not in area_offers._taken_names(store.read(), cfg)
    # Its one remaining item is narrowed to again with new mail that shares a word with it.
    fresh = house_items(store, cfg, words=("Elm", "Pine", "Cedar"), start=10)
    assert ids[3] in {c.id for c in areas.narrowed(store.read(), cfg)}
    assert set(fresh) <= {c.id for c in areas.narrowed(store.read(), cfg)}


def test_an_offer_that_still_stands_keeps_its_name_and_items(env):
    ws, cfg, store = env
    ids = house_items(store, cfg)
    request = area_offers.queue(store, cfg, NOW)
    set_responder(lambda task: answer([op("County house search", "x", ids, store)]))
    run(env, request)
    assert "county house search" in area_offers._taken_names(store.read(), cfg)
    assert not {c.id for c in areas.narrowed(store.read(), cfg)} & set(ids)


# ---- the person's own mail ------------------------------------------------------------------------------------------


ME = "me@example.com"


def my_name(env) -> str:
    """The person's name, once their record says where they write from."""
    _, cfg, store = env
    with store.transaction() as tx:
        me = tx.get("person", cfg.workspace.user.person)
        if not me.data.get("how_to_reach"):
            tx.update("person", me.id, {"how_to_reach": {"email": [ME]}}, _ASSISTANT, read_version=me.version)
        return me.data["full_name"]


def mine(env, words, what, *, sent=False) -> list[str]:
    """To-dos from notes the person mailed to themselves, each a mail of its own; `sent`: read from their sent mail,
    under an address the app doesn't know."""
    _, cfg, store = env
    name = my_name(env)
    sender, more = ("alias@example.com", {"by_you": True}) if sent else (ME, {})
    return [mail_todo(store, cfg, f"{w} the {what}", f"{what}-{w}-{sent}", sender, name, **more) for w in words]


@pytest.mark.parametrize("sent", [False, True], ids=["own address", "sent mail"])
def test_a_no_to_an_area_made_of_the_persons_own_mail_blocks_no_other_area_and_teaches_nothing_about_them(env, sent):
    """Three to-dos about a piano and three about a boiler, all from mails the person sent: a no to the first refused
    the second, and the lesson read "Mail about it from <the person> isn't something you need tracked"."""
    _, cfg, store = env
    piano = mine(env, ("Tune", "Move", "Insure"), "piano for the piano room", sent=sent)
    offer, _ = offer_and_decline(env, piano, name="Piano")
    boiler = mine(env, ("Bleed", "Service", "Replace"), "boiler", sent=sent)
    view = store.read()
    items = [SimpleNamespace(id=i, kind="action") for i in boiler]
    area = SimpleNamespace(name="Home repairs", items=items)
    assert area_offers.problems(view, {i: "action" for i in boiler}, [area], cfg) == []
    lesson = view.get("lesson", view.get("area_offer", offer).data["lesson"])
    assert "Piano" in lesson.data["text"] and my_name(env) not in lesson.data["text"]
    assert offer_mail.turned_down_senders(view, cfg) == {}
    # What they turned down still reaches the same conversation, and somebody else's mail.
    (reach,) = area_offers.declined_reach(view, cfg)
    assert reach.senders == frozenset() and len(reach.threads) == 3


def old_lesson(env, offer: str, senders: str) -> str:
    """The lesson an earlier version left on a turned-down area: wider than the No, and naming who the mail is from."""
    _, cfg, store = env
    record = store.read().get("area_offer", offer)
    name = record.data["name"]
    text = sides.word(cfg, "areas.declined_lesson").format(interest=name)
    text += f" Mail about it from {senders} isn't something you need tracked."
    with store.transaction() as tx:
        lesson = tx.get("lesson", record.data["lesson"])
        tx.update("lesson", lesson.id, {"text": text}, _ASSISTANT, read_version=lesson.version)
    return record.data["lesson"]


@pytest.mark.parametrize("mine_too", [True, False], ids=["the person", "a shop"])
def test_a_saved_lesson_that_says_more_than_the_no_did_is_put_right_and_the_no_still_stands(env, mine_too):
    """S-2998: turning down an area of orders taught that mail from the shop isn't worth following."""
    _, cfg, store = env
    items = mine(env, ("Tune", "Move", "Insure"), "piano for the piano room") if mine_too else house_items(store, cfg)
    offer, change = offer_and_decline(env, items, "Piano")
    who = my_name(env) if mine_too else "Lantern Store"
    wrong = old_lesson(env, offer, who)
    offer_mail.settle(store, cfg, NOW)
    view = store.read()
    assert view.get("lesson", wrong).data["status"] == "discarded"
    now_said = view.get("lesson", view.get("area_offer", offer).data["lesson"])
    assert now_said.id != wrong and now_said.data["status"] == "active"
    assert "Piano" in now_said.data["text"] and who not in now_said.data["text"]
    assert "tracked" not in now_said.data["text"] and "an order" in now_said.data["text"]
    assert areas.narrow_declined_lessons(store, cfg) == 0, "once"
    # Undo of the no takes back what stands in its place too.
    undo_changeset(store, change)
    assert store.read().get("lesson", now_said.id).data["discard_reason"] == UNDONE_REASON


def test_a_lesson_the_person_kept_or_worded_stays(env):
    _, cfg, store = env
    offer, _ = offer_and_decline(env, house_items(store, cfg))
    lesson = old_lesson(env, offer, "Lantern Store")
    for fields in ({"kept_by": cfg.workspace.user.person}, {"kept_by": None, "text": "Their mail is never for me."}):
        with store.transaction() as tx:
            now = tx.get("lesson", lesson)
            tx.update("lesson", lesson, fields, _ASSISTANT, read_version=now.version)
        assert areas.narrow_declined_lessons(store, cfg) == 0
        assert store.read().get("lesson", lesson).data["status"] == "active"
