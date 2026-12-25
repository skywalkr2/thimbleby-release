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
LISTED = [mail(f"new-{n}", LISTINGS, subject=f"New listing {n}") for n in range(3)]
LAMPS = [mail("lamp", OTHER, subject="Lamps today")]
SOLD = {item["title"]: "sales" for item in [*LISTED, *LAMPS]}
WAITS = {"New listing 0", "New listing 1", "New listing 2"}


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
    assert listed.status_code == 200 and "New listing" not in listed.text
    # Nothing of it is read while the person hasn't answered, and "Not now" leaves it where it is.
    assert not [r for r in store.read().list("request") if r.data["state"] == "queued" and r.data.get("set_aside")]
    assert client.post(f"{base}/suggestions/not-now", json={"key": line["key"]}).status_code == 200
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    assert set(folder(ws, store, cfg)) == {"Lamps today"}


def test_no_sets_the_offers_mail_aside_for_that_reason_and_undo_brings_it_back_to_the_offer(app):
    ws, cfg, store, client, base = app
    offer = offered_with_mail(app, offer_first=True)
    done = client.post(f"{base}/areas/dismiss", json={"offer": offer})
    assert done.status_code == 200 and done.json()["mail"] == 5
    found = folder(ws, store, cfg)
    assert set(found) == {*WAITS, "Showing 0", "Showing 1", "Lamps today"}, "the messages its items came from too"
    assert {found[t] for t in (*WAITS, "Showing 0")} == {"you said you don't need this tracked"}
    lesson = store.read().get("lesson", store.read().get("area_offer", offer).data["lesson"])
    assert lesson.data["status"] == "active" and "@" not in lesson.data["text"]
    assert "House search" in lesson.data["text"] and "Someone" in lesson.data["text"], "it names who the mail is from"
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
    row = next(r for r in client.get(f"{base}/set-aside").json()["items"] if r["title"] == "New listing 1")
    assert client.post(f"{base}/set-aside/{row['id']}/work", json={"read_version": row["version"]}).status_code == 200
    arrive(ws, store, [*SEEN, *LISTED, *LAMPS])
    assert "New listing 1" not in folder(ws, store, cfg) and "New listing 0" in folder(ws, store, cfg)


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
    assert set(found) == {*WAITS, "Lamps today"} and "sorted it as sales mail" in found["New listing 0"]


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
