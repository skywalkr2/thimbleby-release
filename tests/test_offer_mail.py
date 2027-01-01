"""Mail an offered area holds waits with the offer (S-1267, design 6.32 and 6.5).

While the assistant's offer to start an area waits, mail from the senders of its items isn't in the Set aside list,
whichever came first, the sorting or the offer. Taking the offer has that mail read, filed under the area; "No" sets it
aside for that reason and leaves one lesson the sorting reads next time; "Not now" changes nothing. Names, senders and
ids are made up here; the AI is the stub."""

from __future__ import annotations

import pytest
import yaml
from fastapi.testclient import TestClient

from engine import offer_mail, set_aside
from engine.ai.adapters.stub import set_responder
from engine.storage import WriteContext
from tests.test_mail_sorting import Account, make, read
from tests.test_set_aside import NOW, mail

LISTINGS = "listings@homes.example.com"
OTHER = "deals@lamps.example.com"
_ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="test.offer_mail")
SEEN = [mail(f"seen-{n}", LISTINGS, subject=f"Showing {n}") for n in range(2)]
LISTED = [mail(f"new-{n}", LISTINGS, subject=f"New house listing {n}") for n in range(3)]
LAMPS = [mail("lamp", OTHER, subject="Lamps today")]
SOLD = {item["title"]: "sales" for item in [*LISTED, *LAMPS]}
WAITS = {"New house listing 0", "New house listing 1", "New house listing 2"}


@pytest.fixture
def account():
    scripted = Account(dict(SOLD))
    set_responder(scripted)
    yield scripted
    set_responder(None)


@pytest.fixture
def app(tmp_path, account):
    from api.app import create_app

    ws, cfg, store = make(tmp_path, SEEN)
    store.close()
    created = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(created)
    client.headers["Authorization"] = "Bearer t"
    yield ws, cfg, created.state.store, client, cfg.server.base_path.rstrip("/") + "/api"
    created.state.store.close()


def arrive(ws, store, items):
    text = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    text["sources"][0]["settings"]["items"] = items
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(text), encoding="utf-8")
    read(ws, store)


def make_offer(store, cfg, name="House search"):
    """An offer over one to-do from each of the first two messages, as a reading of areas leaves one."""
    with store.transaction() as tx:
        items = []
        for source in tx.list("source"):
            if not str((source.data.get("watched") or {}).get("key")).startswith("seen-"):
                continue
            made = tx.create(
                "action",
                {
                    "text": f"Go to {source.data['title']}",
                    "owners": [{"person": cfg.workspace.user.person}],
                    "project": cfg.workspace.project.personal,
                    "source": source.id,
                },
                _ASSISTANT,
            )
            items.append({"kind": "action", "id": made.id})
        assert len(items) == 2
        offer = {"name": name, "why": "Every message is about a house.", "items": items, "offered_at": NOW.isoformat()}
        return tx.create("area_offer", offer, _ASSISTANT).id


def folder(ws, store, cfg):
    return {row["title"]: row["reason"] for row in set_aside.folder(ws, store, cfg)}


def area_line(client, base):
    return next((x for x in client.get(f"{base}/today/queue").json() if x["kind"] == "area"), None)


def offered_with_mail(app, *, offer_first):
    """An offer that waits and later mail from its sender the sorting set aside, in either order."""
    ws, cfg, store, client, base = app
    read(ws, store)
    if offer_first:
        offer = make_offer(store, cfg)
        arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    else:
        arrive(ws, store, [*SEEN, *LISTED])
        assert set(folder(ws, store, cfg)) == WAITS, "with no offer the sorting's word stands"
        offer = make_offer(store, cfg)
        arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    return offer


@pytest.mark.parametrize("offer_first", [True, False], ids=["offer first", "sorting first"])
def test_an_offer_and_the_sorting_on_the_same_mail_leave_it_with_the_offer(app, offer_first):
    ws, cfg, store, client, base = app
    offered_with_mail(app, offer_first=offer_first)
    assert set(folder(ws, store, cfg)) == {"Lamps today"}, "mail from anyone else is set aside as before"
    line = area_line(client, base)
    assert set(line["mail"]) == WAITS and line["count"] == 2
    listed = client.get(f"{base}/handled", params={"tab": "set_aside"})
    assert listed.status_code == 200 and "New house listing" not in listed.text
    # Nothing of it is read while the person hasn't answered, and "Not now" leaves it where it is.
    assert not [r for r in store.read().list("request") if r.data["state"] == "queued" and r.data.get("set_aside")]
    assert client.post(f"{base}/suggestions/not-now", json={"key": line["key"]}).status_code == 200
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    assert set(folder(ws, store, cfg)) == {"Lamps today"}


def test_no_sets_the_offers_mail_aside_for_that_reason_and_undo_brings_it_back_to_the_offer(app):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    done = client.post(f"{base}/areas/dismiss", json={"offer": offer})
    assert done.status_code == 200 and done.json()["mail"] == 3
    found = folder(ws, store, cfg)
    # What its items came from was read and led to something: an order or a deadline in it isn't put out of sight.
    assert set(found) == {*WAITS, "Lamps today"}
    assert {found[t] for t in WAITS} == {"you said you don't need this tracked"}
    lesson = store.read().get("lesson", store.read().get("area_offer", offer).data["lesson"])
    assert lesson.data["status"] == "active" and "@" not in lesson.data["text"]
    assert "House search" in lesson.data["text"] and "Someone" not in lesson.data["text"], "it is about no sender"
    # Undo: the offer stands again with its mail, and the messages already read are no longer set aside.
    assert client.post(f"{base}/changesets/{done.json()['changeset']}/undo", json={}).status_code == 200
    assert set(folder(ws, store, cfg)) == {"Lamps today"}
    assert set(area_line(client, base)["mail"]) == WAITS


def test_after_a_no_the_next_mail_from_that_sender_is_set_aside_with_what_was_learned_named(app, account):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    client.post(f"{base}/areas/dismiss", json={"offer": offer})
    lesson = store.read().get("lesson", store.read().get("area_offer", offer).data["lesson"])
    later = mail("later", LISTINGS, subject="Open house on Sunday")
    account.answers["Open house on Sunday"] = "sales"
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS, later])
    assert lesson.data["text"] in account.tasks[-1].stable, "the sorting reads what the No taught"
    assert folder(ws, store, cfg)["Open house on Sunday"] == "you said you don't need House search tracked"
    # "That's wrong" on what was learned ends it: later mail is what the sorting makes of it.
    with store.transaction() as tx:
        now = tx.get("lesson", lesson.id)
        fields = {"status": "discarded", "discard_reason": "wrong"}
        tx.update("lesson", lesson.id, fields, _ASSISTANT, read_version=now.version)
    last = mail("last", LISTINGS, subject="One more house")
    account.answers["One more house"] = "sales"
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS, later, last])
    assert lesson.data["text"] not in account.tasks[-1].stable
    assert "sorted it as sales mail" in folder(ws, store, cfg)["One more house"]


def test_a_message_the_person_brought_in_after_a_no_stays_in(app):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    client.post(f"{base}/areas/dismiss", json={"offer": offer})
    row = next(r for r in client.get(f"{base}/set-aside").json()["items"] if r["title"] == "New house listing 1")
    assert client.post(f"{base}/set-aside/{row['id']}/work", json={"read_version": row["version"]}).status_code == 200
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    assert "New house listing 1" not in folder(ws, store, cfg) and "New house listing 0" in folder(ws, store, cfg)


def test_taking_the_offer_has_its_mail_read_filed_under_the_area(app):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    kept = client.post(f"{base}/areas/keep", json={"offer": offer, "name": "Houses"})
    assert kept.status_code == 200
    assert set(folder(ws, store, cfg)) == {"Lamps today"}
    view = store.read()
    mine = [r for r in view.list("request") if r.data.get("project") == kept.json()["project"]]
    titles = {view.get("source", r.data["source"]).data["title"] for r in mine if r.data.get("source")}
    assert titles == WAITS and all(r.data["state"] != "done" and not r.data.get("set_aside") for r in mine)


def test_an_offer_that_stops_standing_by_itself_gives_its_mail_back_as_the_sorting_had_it(app):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    with store.transaction() as tx:
        for item in tx.get("area_offer", offer).data["items"]:
            found = tx.get("action", item["id"])
            tx.update("action", found.id, {"status": "dropped"}, _ASSISTANT, read_version=found.version)
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    found = folder(ws, store, cfg)
    assert set(found) == {*WAITS, "Lamps today"} and "sorted it as sales mail" in found["New house listing 0"]


def test_what_the_person_or_their_rule_set_aside_is_never_taken_into_an_offer(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    offer = make_offer(store, cfg)
    kept = next(s for s in store.read().list("snapshot") if s.data["title"] == "Showing 0")
    assert client.post(f"{base}/mail/{kept.id}/set-aside", json={"section": "sales"}).status_code == 200
    arrive(ws, store, [*SEEN, *LISTED])
    assert set(folder(ws, store, cfg)) == {"Showing 0"} and offer


def test_a_no_never_sets_the_persons_own_messages_aside_and_gives_back_those_an_earlier_version_did(app):
    """The area's items came from mail the person sent themselves: their own messages went to Set aside."""
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    view = store.read()
    source = offer_mail.messages_of(view, [(i["kind"], i["id"]) for i in view.get("area_offer", offer).data["items"]])
    address = offer_mail._address(source[0].data)
    with store.transaction() as tx:
        me = tx.get("person", cfg.workspace.user.person)
        reach = {"email": [address]}
        tx.update("person", me.id, {"how_to_reach": reach}, _ASSISTANT, read_version=me.version)
    assert client.post(f"{base}/areas/dismiss", json={"offer": offer}).status_code == 200
    mine = [s for s in source if offer_mail._address(s.data) == address]
    assert mine and not any(store.read().get("snapshot", s.id).data.get("set_aside") for s in mine)

    with store.transaction() as tx:  # as the earlier version left it
        snap = tx.get("snapshot", mine[0].id)
        mark = offer_mail._declined(cfg, offer, {}, NOW)
        tx.update("snapshot", snap.id, {"set_aside": mark}, _ASSISTANT, read_version=snap.version)
    offer_mail.settle(store, cfg, NOW, ws)
    assert not store.read().get("snapshot", mine[0].id).data.get("set_aside")


SHOP = "alerts@shop.example.com"
BOOKS = ["The Lantern Key, a novel, shipped", "Old maps and novels: your books arrived"]
GAMES = ["Your handheld console shipped", "A case for your handheld console"]
FROM_SHOP = {
    "New for you: more books like The Lantern Key": "Book collecting",
    "Back in stock: a handheld with a bigger screen": "Handheld games",
    "Your vacuum cleaner bags have shipped": None,
}


def two_offers(app):
    """Two areas suggested from one shop's mail, the one about books first, and three more messages of the shop's."""
    ws, cfg, store, client, base = app
    seen = [mail(f"shop-{n}", SHOP, subject=subject) for n, subject in enumerate([*BOOKS, *GAMES])]
    arrive(ws, store, [*SEEN, *seen])
    offers = {}
    for name, subjects in (("Book collecting", BOOKS), ("Handheld games", GAMES)):
        with store.transaction() as tx:
            items = []
            for source in [s for s in tx.list("source") if s.data["title"] in subjects]:
                action = {
                    "text": f"Look for the parcel: {source.data['title']}",
                    "owners": [{"person": cfg.workspace.user.person}],
                    "project": cfg.workspace.project.personal,
                    "source": source.id,
                }
                items.append({"kind": "action", "id": tx.create("action", action, _ASSISTANT).id})
            assert len(items) == 2
            made = {"name": name, "why": "They are about it.", "items": items, "offered_at": NOW.isoformat()}
            offers[name] = tx.create("area_offer", made, _ASSISTANT).id
    return offers, [*SEEN, *seen], [mail(f"more-{n}", SHOP, subject=s) for n, s in enumerate(FROM_SHOP)]


def waiting(store, offers):
    view = store.read()
    return {name: {s.data["title"] for s in offer_mail.held(view, offer)} for name, offer in offers.items()}


ABOUT = {name: {t for t, a in FROM_SHOP.items() if a == name} for name in ("Book collecting", "Handheld games")}
NEITHER = {t for t, a in FROM_SHOP.items() if a is None}


def test_a_message_waits_with_the_area_it_is_about_and_one_about_neither_stays_in_the_folder(app, account):
    ws, cfg, store, client, base = app
    account.answers.update({t: "sales" for t in FROM_SHOP})
    offers, before, more = two_offers(app)
    arrive(ws, store, [*before, *more])
    assert waiting(store, offers) == ABOUT
    assert set(folder(ws, store, cfg)) == NEITHER

    # Starting the first area reads only what is about it; the other area's mail goes on waiting with that one.
    kept = client.post(f"{base}/areas/keep", json={"offer": offers["Book collecting"], "name": "Books"}).json()
    view = store.read()
    filed = [r for r in view.list("request") if r.data.get("project") == kept["project"] and r.data.get("source")]
    assert {view.get("source", r.data["source"]).data["title"] for r in filed} == ABOUT["Book collecting"]
    assert waiting(store, offers) == {**ABOUT, "Book collecting": set()}
    assert set(folder(ws, store, cfg)) == NEITHER


@pytest.mark.parametrize("answer", [None, "keep", "dismiss"])
def test_mail_an_earlier_version_left_with_the_wrong_area_goes_where_it_belongs(app, account, answer):
    """All of the shop's mail waited with the oldest suggestion, whatever it was about."""
    ws, cfg, store, client, base = app
    account.answers.update({t: "sales" for t in FROM_SHOP})
    offers, before, more = two_offers(app)
    arrive(ws, store, [*before, *more])
    first = offers["Book collecting"]
    with store.transaction() as tx:
        for snap in [s for s in tx.list("snapshot") if s.data["title"] in FROM_SHOP]:
            was = {k: v for k, v in (snap.data.get("with_offer") or snap.data["set_aside"]).items() if k != "at"}
            fields = {"set_aside": None, "with_offer": {**was, "offer": first}}
            tx.update("snapshot", snap.id, fields, _ASSISTANT, read_version=snap.version)
    if answer:
        assert client.post(f"{base}/areas/{answer}", json={"offer": first}).status_code == 200
    offer_mail.settle(store, cfg, NOW, ws)
    now = waiting(store, offers)
    assert now["Handheld games"] == ABOUT["Handheld games"]
    assert now["Book collecting"] == (set() if answer else ABOUT["Book collecting"])
    found = folder(ws, store, cfg)
    assert all("sorted it as sales mail" in found[title] for title in NEITHER), "its own reason, not the area's"
    assert not ABOUT["Handheld games"] & set(found)


def test_after_a_no_only_mail_about_that_interest_is_said_to_be_what_the_person_turned_down(app, account):
    ws, cfg, store, client, base = app
    account.answers.update({t: "sales" for t in FROM_SHOP})
    offers, before, more = two_offers(app)
    client.post(f"{base}/areas/dismiss", json={"offer": offers["Book collecting"]})
    arrive(ws, store, [*before, *more])
    found = folder(ws, store, cfg)
    for title in ABOUT["Book collecting"]:
        assert found[title] == "you said you don't need Book collecting tracked"
    for title in NEITHER:
        assert "sorted it as sales mail" in found[title]


@pytest.mark.parametrize(
    "subject, area",
    [
        ("Order 4471902 is on its way", "games"),  # the number one of its items holds
        ("The Lantern Key: a handheld novel", None),  # both are told as well as each other
        ("Your parcel has shipped", None),  # one ordinary word says nothing
        ("Maps and novels from the shop", "books"),
        ("", None),
    ],
)
def test_the_area_a_subject_is_about(app, subject, area):
    from engine import offer_about

    cfg = app[1]
    words = {
        "books": offer_about.words_of(cfg, "Book collecting", ["The Lantern Key, a novel, shipped", "Old maps"]),
        "games": offer_about.words_of(cfg, "Handheld games", ["Order 4471902: console and case shipped"]),
    }
    assert offer_about.about(subject, words, "Lamps <x@shop.example.com>") == area


def test_a_suggestion_is_on_personals_side_after_what_is_due_and_lists_one_case_once(app, account):
    ws, cfg, store, client, base = app
    told = {
        "Case 88120447: we have your question about the books": "the case",
        "Your books case 88120447 was answered": "the case",
        "2 new books for your search: old maps": "the search",
        "5 new books for your search: old maps": "the search",
        "New books this week": "one of its own",
    }
    account.answers.update({t: "sales" for t in told})
    offers, before, _ = two_offers(app)
    arrive(ws, store, [*before, *(mail(f"told-{n}", SHOP, subject=s) for n, s in enumerate(told))])
    with store.transaction() as tx:
        late = {
            "text": "Order the lamps",
            "owners": [{"person": cfg.workspace.user.person}],
            "due": NOW.date().isoformat(),
        }
        tx.create("action", late, WriteContext(actor="pm", trust="trusted", op="test.offer_mail"))
    queue = client.get(f"{base}/today/queue").json()
    lines = [x for x in queue if x["kind"] == "area"]
    assert {x["subject"] for x in lines} == set(offers.values())
    assert [x["kind"] for x in queue if x["group"] != "setup"][-2:] == ["area", "area"]
    assert {x["side"] for x in lines} == {cfg.workspace.project.personal}
    line = next(x for x in lines if x["subject"] == offers["Book collecting"])
    assert len(line["mail"]) == len(set(told.values())) and sum(line["mail_told"]) == len(told)
    assert {told[t] for t in line["mail"]} == set(told.values())
    assert line["count"] == sum(line["names_told"]) == 2


@pytest.mark.parametrize(
    "first, second, rows",
    [
        ("Chapter 3 shipped", "Chapter 4 shipped", 2),
        ("New listing: 12 Oak Lane 19103", "New listing: 9 Elm Lane 19103", 2),
        ("Order 4471902 shipped", "Refund for order 4471902", 1),
        ("Re: The lamp you sold", "The lamp you sold", 1),
        ("Market on 20261219", "Concert on 20261219", 2),
    ],
)
def test_two_different_things_are_never_one_row(app, first, second, rows):
    from engine import offer_about

    assert len(offer_about.told_once(app[1], [(first, ()), (second, ())])) == rows
