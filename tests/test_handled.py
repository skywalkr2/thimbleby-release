"""Handled for you (design 7.20; P45, P46, P47): what was set aside before it was read (mail, and changes a rule
closed) and mail read with nothing to do are two lists on one screen; an item is in one of them at most; rows are
grouped by kind, by reason or by sender, newest first, and searched; every row offers Treat as personal, Treat as work
and Always set aside mail like this, each recording a signal, and Treat as work or personal can be undone. There is
no Keep set aside. Senders are made up."""

import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import sides
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.handled import registrable_domain
from engine.watch import refresh
from tests.test_pipeline import answers
from tests.test_set_aside import mail, make, requests_in

NOW = datetime.now(UTC).replace(microsecond=0)
CODES = "no-reply@codes.example.com"
SHOP_LIST = "offers@lists.first-shop.example"
SHOP_LIST_TWO = "deals@promos.other-shop.example"
COLLEAGUE = "colleague@work.example.com"
POWER = "billing@power.example.com"


@pytest.fixture(autouse=True)
def _reset():
    yield
    set_responder(None)


def code_mail(n):
    return mail(
        f"code-{n}", CODES, subject="Your verification code", body=f"Your verification code is 48291{n}.", hours=n
    )


def called(item, name):
    """The same mail, from a sender that gives this display name."""
    sender = item["message"]["sender"].replace("Someone", name)
    return {
        **item,
        "author": sender,
        "text": item["text"].replace("Someone", name),
        "message": {**item["message"], "sender": sender},
    }


def promo(key, sender, hours, name="First Shop"):
    return called(mail(key, sender, bulk=True, subject=f"Sale {key}", hours=hours), name)


def read_with_nothing(ws, cfg, store, request_ids):
    """The assistant reads each request and finds nothing to record, so each closes by itself."""
    answers({"summary": "Nothing needs recording.", "ops": []})
    for request in request_ids:
        process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def subject_of(store, request_id):
    """The subject the request's saved message carries."""
    request = store.read().get("request", request_id)
    return store.read().get("source", request.data["source"]).data["title"]


def start(tmp_path, items, read=(), **watch):
    """A workspace that has read `items`: the set-aside ones are marked, and the assistant has read the mail whose
    subject is in `read` with nothing to do. Returns the app's pieces."""
    ws, cfg, store = make(tmp_path, items, **watch)
    result = refresh(ws, store, cfg, "m", NOW)
    read_with_nothing(ws, cfg, store, [r for r in result.new if subject_of(store, r) in read])
    if sides.personal_project(store.read(), cfg) is None:
        sides.make_personal(store, cfg)
    store.close()
    created = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(created)
    client.headers["Authorization"] = "Bearer t"
    return ws, cfg, created.state.store, client, cfg.server.base_path.rstrip("/") + "/api"


@pytest.fixture
def app(tmp_path):
    items = [
        code_mail(1),
        promo("sale-a", SHOP_LIST, 2),
        promo("sale-b", SHOP_LIST, 3),
        promo("sale-c", SHOP_LIST_TWO, 4, "Other Shop"),
        mail("lunch", COLLEAGUE, subject="Lunch is moved", body="Lunch moves to one o'clock.", hours=5),
        mail("statement", POWER, subject="Your statement is ready", body="Amount due 64.20 by the 12th.", hours=6),
    ]
    ws, cfg, store, client, base = start(tmp_path, items, read=("Lunch is moved", "Your statement is ready"))
    yield ws, cfg, store, client, base
    store.close()


def ids(view, tab=None):
    return {i["id"] for g in view["groups"] for i in g["items"] if tab is None or i["tab"] == tab}


def titles(view):
    return [i["title"] for g in view["groups"] for i in g["items"]]


def get(client, base, **params):
    shown = client.get(f"{base}/handled", params=params)
    assert shown.status_code == 200, shown.text
    return shown.json()


def row(view, title):
    return next(i for g in view["groups"] for i in g["items"] if i["title"] == title)


def test_the_two_lists_hold_different_mail_and_no_mail_is_in_both(app):
    ws, cfg, store, client, base = app
    aside, read = get(client, base, tab="set_aside"), get(client, base, tab="read")
    assert aside["counts"] == read["counts"] == {"work": 0, "set_aside": 4, "read": 2}
    assert {i["tab"] for g in aside["groups"] for i in g["items"]} == {"set_aside"}
    assert {i["tab"] for g in read["groups"] for i in g["items"]} == {"read"}
    assert not (ids(aside) & ids(read))
    assert sorted(titles(read)) == ["Lunch is moved", "Your statement is ready"]
    # The folder's own list and the first tab agree, and neither holds the read mail.
    folder = {i["id"] for i in client.get(f"{base}/set-aside").json()["items"]}
    assert folder == ids(aside)


def test_mail_read_with_nothing_to_do_is_in_handled_and_not_a_row_of_what_changed(app):
    ws, cfg, store, client, base = app
    read = get(client, base, tab="read")
    assert sorted(titles(read)) == ["Lunch is moved", "Your statement is ready"]
    rows = client.get(f"{base}/changes").json()
    nothing = [r for r in rows if r["changeset"] is not None and not r["changeset"]["ops"] and r["state"] == "done"]
    assert nothing == [], "a read that recorded nothing is not a change"


def test_rows_are_grouped_by_kind_by_default_with_unique_keys_a_count_and_newest_first(app):
    ws, cfg, store, client, base = app
    view = get(client, base, tab="set_aside")
    assert view["group"] == "kind"
    keys = [g["key"] for g in view["groups"]]
    assert len(keys) == len(set(keys)) and set(keys) == {"kind:sales", "kind:notices"}
    assert all(g["label"] is None for g in view["groups"]), "the screen words a kind"
    by_key = {g["key"]: g for g in view["groups"]}
    sales = by_key["kind:sales"]
    assert sales["count"] == 3 and [i["title"] for i in sales["items"]] == ["Sale sale-a", "Sale sale-b", "Sale sale-c"]
    assert [i["title"] for i in by_key["kind:notices"]["items"]] == ["Your verification code"]
    # Groups are ordered by their newest row: the code mail is newer than all the bulk mail.
    assert keys == ["kind:notices", "kind:sales"]
    read = get(client, base, tab="read")
    assert read["group"] == "kind" and {g["key"] for g in read["groups"]} == {"kind:bills", "kind:other"}


def test_grouped_by_reason_each_group_is_named_by_its_words_and_a_read_mail_falls_back_to_its_kind(app):
    ws, cfg, store, client, base = app
    view = get(client, base, tab="set_aside", group="reason")
    assert view["group"] == "reason"
    assert all(g["key"] == g["label"] and g["key"] for g in view["groups"]), "a reason group is named by its words"
    by_reason = {g["key"]: g for g in view["groups"]}
    bulk = next(g for g in view["groups"] if any(i["title"] == "Sale sale-a" for i in g["items"]))
    assert bulk["count"] == 3 and [i["title"] for i in bulk["items"]] == ["Sale sale-a", "Sale sale-b", "Sale sale-c"]
    other = next(g for g in view["groups"] if g is not bulk)
    assert [i["title"] for i in other["items"]] == ["Your verification code"] and len(by_reason) == 2
    assert view["groups"] == [other, bulk]
    read = get(client, base, tab="read", group="reason")
    assert {g["key"] for g in read["groups"]} == {"kind:bills", "kind:other"}, "a mail read has no reason, so its kind"
    assert all(g["label"] is None for g in read["groups"]), "the screen words a kind"


def test_every_row_says_what_kind_of_item_it_is_and_the_list_names_the_kinds_it_holds(app):
    ws, cfg, store, client, base = app
    view = get(client, base, tab="set_aside")
    assert {i["item"] for g in view["groups"] for i in g["items"]} == {"mail"}
    assert view["kinds"] == [{"item": "mail", "count": 4}]
    assert get(client, base, tab="set_aside", item="mail")["counts"]["set_aside"] == 4
    assert get(client, base, tab="set_aside", item="file")["groups"] == []
    assert get(client, base, tab="set_aside", item="file")["kinds"] == [{"item": "mail", "count": 4}], (
        "the filter stays"
    )
    assert view["page_rows"] == cfg.ui.handled_rows_shown == 25


def test_a_row_says_whether_anyone_known_has_the_senders_address(app):
    """A name on a mail is whatever its writer typed, so the screen shows the address beside it unless a known person
    has that address, in any case."""
    ws, cfg, store, client, base = app
    assert row(get(client, base, tab="read"), "Lunch is moved")["sender_known"] is False
    made = client.post(
        f"{base}/people", json={"full_name": "Robin Sample", "how_to_reach": {"email": [COLLEAGUE.upper()]}}
    )
    assert made.status_code == 200, made.text
    assert row(get(client, base, tab="read"), "Lunch is moved")["sender_known"] is True
    assert row(get(client, base, tab="set_aside"), "Sale sale-a")["sender_known"] is False


def test_the_other_grouping_is_by_sender(app):
    ws, cfg, store, client, base = app
    view = get(client, base, tab="set_aside", group="sender")
    assert view["group"] == "sender"
    by_sender = {g["key"]: g for g in view["groups"]}
    first, second = registrable_domain(SHOP_LIST.partition("@")[2]), registrable_domain(SHOP_LIST_TWO.partition("@")[2])
    assert by_sender[first]["count"] == 2 and by_sender[second]["count"] == 1
    assert by_sender[first]["label"] == "First Shop", "the sender's name as the message gave it"
    assert [i["title"] for i in by_sender[first]["items"]] == ["Sale sale-a", "Sale sale-b"]


def test_the_account_grouping_is_by_the_source_a_row_came_in_on(app):
    ws, cfg, store, client, base = app
    view = get(client, base, tab="set_aside", group="account")
    assert view["group"] == "account"
    shown = [i["source"] for g in view["groups"] for i in g["items"]]
    assert shown and all(g["label"] == (g["items"][0]["source"] or None) for g in view["groups"])
    assert sum(g["count"] for g in view["groups"]) == len(shown)
    assert len({g["key"] for g in view["groups"]}) == len({s.lower() for s in shown})


def test_the_settings_grouping_applies_when_none_is_asked_for(tmp_path):
    ws, cfg, store, client, base = start(tmp_path, [promo("one", SHOP_LIST, 1)])
    try:
        assert get(client, base)["group"] == "kind"
        (ws.config_dir / "ui.yaml").write_text("version: 1\nhandled_group: sender\n", encoding="utf-8")
        assert get(client, base)["group"] == "sender"
        assert get(client, base, group="reason")["group"] == "reason"
        (ws.config_dir / "ui.yaml").write_text("version: 1\nhandled_group: reason\n", encoding="utf-8")
        assert get(client, base)["group"] == "reason"
    finally:
        store.close()


def test_a_search_narrows_by_sender_subject_and_kind_and_leaves_the_counts_alone(app):
    ws, cfg, store, client, base = app
    assert titles(get(client, base, tab="set_aside", q="sale-b")) == ["Sale sale-b"]
    assert len(titles(get(client, base, tab="set_aside", q="PROMOS.other-shop"))) == 1, "an address, in any case"
    assert len(titles(get(client, base, tab="set_aside", q="sales"))) == 3, "a kind"
    assert len(titles(get(client, base, tab="set_aside", q="sale zebra"))) == 0, "every word must be found"
    none = get(client, base, tab="read", q="no such words")
    assert none["groups"] == [] and none["counts"] == {"work": 0, "set_aside": 4, "read": 2}
    assert titles(get(client, base, tab="read", q="bills")) == ["Your statement is ready"]
    assert len(titles(get(client, base, tab="set_aside", q="mailing list"))) == 3, "a reason"


def test_each_row_carries_what_its_choices_need(app):
    ws, cfg, store, client, base = app
    aside = row(get(client, base, tab="set_aside"), "Sale sale-a")
    assert aside["address"] == SHOP_LIST and aside["reason"] and aside["section"] == "sales"
    assert "link" in aside and aside["domain"] == "lists.first-shop.example"
    read = row(get(client, base, tab="read"), "Lunch is moved")
    assert read["reason"] is None and read["request"] and read["saved"]
    assert read["section"] == cfg.watch.handled_rule_section == "notices"


def test_a_personal_message_from_a_friend_is_not_on_the_set_aside_tab_and_is_filed_under_personal(tmp_path):
    from tests.test_mail_sorting import Account

    friend = mail("hello", "friend@club.example.com", subject="Dinner on Friday", body="Are you free for dinner?")
    set_responder(Account(answers={"Dinner on Friday": "personal", "Sale sale-a": "sales"}))
    ws, cfg, store, client, base = start(tmp_path, [friend, promo("sale-a", SHOP_LIST, 2)], sorting="ai")
    try:
        aside = get(client, base, tab="set_aside")
        assert titles(aside) == ["Sale sale-a"] and aside["counts"] == {"work": 0, "set_aside": 1, "read": 0}
        assert "Dinner on Friday" not in titles(get(client, base, tab="read"))
        (made,) = [
            r
            for r in requests_in(store, "queued")
            if store.read().get("source", r.data["source"]).data["title"] == "Dinner on Friday"
        ]
        assert made.data["project"] == sides.personal_project(store.read(), cfg)
    finally:
        store.close()


def test_a_message_an_earlier_version_set_aside_as_personal_still_lists_and_offers_both_treat_choices(app):
    from engine.set_aside import set_aside_item

    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    set_aside_item(store, item["id"], "personal")
    old = row(get(client, base, tab="set_aside"), "Sale sale-a")
    assert old["kind"] == "personal" and old["section"] == cfg.watch.handled_rule_section, "a rule can't be personal"
    assert "kind:personal" in {g["key"] for g in get(client, base, tab="set_aside")["groups"]}
    done = client.post(f"{base}/handled/{old['id']}/personal", json={"read_version": old["version"]})
    assert done.status_code == 200, done.text
    assert store.read().get("request", done.json()["request"]).data["project"] == sides.personal_project(
        store.read(), cfg
    )
    other = row(get(client, base, tab="set_aside"), "Sale sale-b")
    set_aside_item(store, other["id"], "personal")
    again = row(get(client, base, tab="set_aside"), "Sale sale-b")
    assert client.post(f"{base}/handled/{again['id']}/work", json={"read_version": again["version"]}).status_code == 200


def test_treat_as_work_on_set_aside_mail_hands_it_in_records_a_signal_and_undo_sets_it_aside_again(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    stale = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"] + 9})
    assert stale.status_code == 409
    # The screen then says that nothing was saved and shows what it is now, never that the change is kept.
    assert stale.headers["X-Cockpit-Needs"] == "look-again"
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]})
    assert done.status_code == 200, done.text
    assert done.json()["request"] in {r.id for r in requests_in(store, "queued")}
    signals = [s.data for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert len(signals) == 1 and signals[0]["note"] == "The person marked this message as work."
    view = get(client, base, tab="set_aside")
    assert item["id"] not in ids(view) and view["counts"]["set_aside"] == 3
    back = client.post(f"{base}/mail/{item['id']}/set-aside", json={"section": item["section"]})
    assert back.status_code == 200
    assert item["id"] in ids(get(client, base, tab="set_aside"))


def test_undo_of_bring_it_in_puts_the_message_back_with_its_original_reason_and_group(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    mark_before = store.read().get("snapshot", item["id"]).data["set_aside"]
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]}).json()
    # The answer carries the mark the message left with, so Undo can restore it exactly.
    assert {k: v for k, v in done["was"].items() if v is not None} == {
        k: v for k, v in mark_before.items() if k in ("section", "rule", "reason", "by", "at")
    }
    back = client.post(f"{base}/mail/{item['id']}/set-aside", json={"section": done["section"], "restore": done["was"]})
    assert back.status_code == 200, back.text
    again = row(get(client, base, tab="set_aside"), "Sale sale-a")
    assert again["section"] == item["section"] and again["reason"] == item["reason"]
    assert store.read().get("snapshot", item["id"]).data["set_aside"]["reason"] == mark_before["reason"]
    assert store.read().get("snapshot", item["id"]).data["set_aside"].get("by") == mark_before.get("by")


def test_treat_as_personal_on_set_aside_mail_files_it_under_the_personal_project(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-b")
    done = client.post(f"{base}/handled/{item['id']}/personal", json={"read_version": item["version"]})
    assert done.status_code == 200, done.text
    request = store.read().get("request", done.json()["request"])
    assert request.data["project"] == sides.personal_project(store.read(), cfg)
    signals = [s.data for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert len(signals) == 1 and signals[0]["note"] == "The person marked this message as personal."


def test_treat_as_a_side_files_the_hand_in_under_that_side_on_either_list_and_refuses_what_is_not_a_side(app):
    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    side = sides.set_business(ws, store, cfg, BUSINESS_NAME, kind="business").project
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    refused = client.post(
        f"{base}/handled/{item['id']}/work", json={"read_version": item["version"], "side": "PRJ-404"}
    )
    assert refused.status_code == 409 and "isn't one of your sides" in refused.json()["detail"]
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"], "side": side})
    assert done.status_code == 200, done.text
    assert store.read().get("request", done.json()["request"]).data["project"] == side
    read = row(get(client, base, tab="read"), "Lunch is moved")
    again = client.post(f"{base}/handled/{read['id']}/work", json={"read_version": read["version"], "side": side})
    assert again.status_code == 200, again.text
    assert store.read().get("request", again.json()["request"]).data["project"] == side
    # With no side named, nothing is filed by the choice itself.
    plain = row(get(client, base, tab="set_aside"), "Sale sale-b")
    made = client.post(f"{base}/handled/{plain['id']}/work", json={"read_version": plain["version"]})
    assert not store.read().get("request", made.json()["request"]).data.get("project")


def test_a_row_carries_the_one_side_its_source_serves_and_the_side_filter_narrows_the_lists_and_counts(app):
    import yaml

    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    side = sides.set_business(ws, store, cfg, BUSINESS_NAME, kind="business").project
    personal = sides.personal_project(store.read(), cfg)
    everything = get(client, base, tab="set_aside")
    # The source serves no side yet: its mail is not assigned, and counts once, as that, never under every side.
    assert {i["side"] for g in everything["groups"] for i in g["items"]} == {sides.UNASSIGNED}
    for chosen in (side, personal):
        assert titles(get(client, base, tab="set_aside", side=chosen)) == []
        assert get(client, base, tab="set_aside", side=chosen)["counts"] == {"work": 0, "set_aside": 0, "read": 0}
    unassigned = get(client, base, tab="set_aside", side=sides.UNASSIGNED)
    assert titles(unassigned) == titles(everything) and unassigned["counts"] == everything["counts"]
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["sources"][0]["sides"] = [side]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    # A side set later moves the mail already read: no new read is needed.
    assert titles(get(client, base, tab="set_aside", side=sides.UNASSIGNED)) == []
    mine = get(client, base, tab="set_aside", side=side)
    assert titles(mine) == titles(everything) and {i["side"] for g in mine["groups"] for i in g["items"]} == {side}
    elsewhere = get(client, base, tab="set_aside", side=personal)
    assert titles(elsewhere) == [] and elsewhere["counts"] == {"work": 0, "set_aside": 0, "read": 0}
    # A source that serves two sides says neither alone: its mail shows under each of the two, and under no other choice
    # (H4-03: it used to show under every side, even one the connection does not serve).
    config["sources"][0]["sides"] = [side, personal]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    for chosen in (personal, side):
        both = get(client, base, tab="set_aside", side=chosen)
        assert titles(both) == titles(everything) and {i["side"] for g in both["groups"] for i in g["items"]} == {None}
    assert titles(get(client, base, tab="set_aside", side=sides.UNASSIGNED)) == []
    other = get(client, base, tab="set_aside", side="PRJ-no-such-side")
    assert titles(other) == [] and other["counts"] == {"work": 0, "set_aside": 0, "read": 0}


def test_the_handled_count_follows_the_side_choice_as_the_lists_do(app):
    import yaml

    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    side = sides.set_business(ws, store, cfg, BUSINESS_NAME, kind="business").project
    personal = sides.personal_project(store.read(), cfg)
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    for serves in ([], [side], [personal], [side, personal]):
        config["sources"][0]["sides"] = serves
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        for chosen in (None, side, personal, sides.UNASSIGNED):
            query = f"?side={chosen}" if chosen else ""
            counted = client.get(f"{base}/handled/counts{query}").json()
            listed = get(client, base, tab="set_aside", side=chosen)["counts"] if chosen else None
            if listed is not None:
                assert {k: counted[k] for k in ("work", "set_aside", "read")} == listed, (serves, chosen)
    # The one thing the count must never do: count under a side what the lists leave out of it.
    config["sources"][0]["sides"] = [side]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert client.get(f"{base}/handled/counts?side={personal}").json()["set_aside"] == 0
    assert client.get(f"{base}/handled/counts?side={side}").json()["set_aside"] > 0


def test_treat_as_work_on_mail_read_with_nothing_to_do_reads_it_again_and_records_a_signal(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="read"), "Lunch is moved")
    earlier = store.read().get("request", item["request"])
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]})
    assert done.status_code == 200, done.text
    made = store.read().get("request", done.json()["request"])
    assert made.data["state"] == "queued" and made.id != earlier.id and not made.data.get("project")
    (signal,) = [s.data for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert signal["refs"] == [earlier.id] and signal["changeset"] == earlier.data["changeset"]
    assert "nothing to do" in signal["note"]
    view = get(client, base, tab="read")
    assert item["id"] not in ids(view), "it is being read again, so it is not listed as read with nothing to do"
    assert view["counts"]["read"] == 1 and item["id"] not in ids(get(client, base, tab="set_aside"))


def test_treat_as_personal_on_mail_read_with_nothing_to_do_files_the_new_read_under_personal(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="read"), "Your statement is ready")
    done = client.post(f"{base}/handled/{item['id']}/personal", json={"read_version": item["version"]})
    assert done.status_code == 200, done.text
    made = store.read().get("request", done.json()["request"])
    assert made.data["project"] == sides.personal_project(store.read(), cfg) and made.data["state"] == "queued"
    (signal,) = [s.data for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert "treated as personal" in signal["note"]


def test_undo_takes_the_new_read_back_while_it_is_waiting_and_not_after_it_started(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="read"), "Lunch is moved")
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]}).json()
    undone = client.post(f"{base}/handled/{item['id']}/undo", json={"read_version": done["version"]})
    assert undone.status_code == 200, undone.text
    assert item["id"] in ids(get(client, base, tab="read")), "listed as read with nothing to do again"
    assert store.read().get("request", done["request"]).data["dismissed"] is True
    again = row(get(client, base, tab="read"), "Lunch is moved")
    second = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": again["version"]}).json()
    with store.transaction() as tx:
        waiting = tx.get("request", second["request"])
        tx.update("request", waiting.id, {"state": "running"}, _engine(), read_version=waiting.version)
    refused = client.post(f"{base}/handled/{item['id']}/undo", json={"read_version": second["version"]})
    assert refused.status_code == 409 and "started" in refused.json()["detail"]


def _engine():
    from engine.storage import WriteContext

    return WriteContext(actor="engine", trust="trusted", op="test")


def test_a_choice_on_a_mail_that_is_in_neither_list_is_refused(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="read"), "Lunch is moved")
    client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]})
    again = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"]})
    assert again.status_code == 409
    assert client.post(f"{base}/handled/NOPE/work", json={"read_version": 1}).status_code == 404


def test_always_set_aside_on_a_read_row_files_it_in_the_configured_section_and_records_a_signal(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="read"), "Lunch is moved")
    fp = client.get(f"{base}/settings").json()["fingerprint"]
    body = {"fingerprint": fp, "choice": item["section"], "senders": [item["address"]], "mail": item["id"]}
    assert client.post(f"{base}/watch/sorting", json=body).status_code == 200
    (signal,) = [s.data for s in store.read().list("signal") if s.data["kind"] == "set_aside"]
    assert "Always" in signal["note"] and signal["refs"] == [item["id"]]


def test_there_is_no_keep_set_aside_choice_anywhere(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    for path in (
        f"set-aside/{item['id']}/confirm",
        f"set-aside/{item['id']}/keep",
        "set-aside/confirm",
        "handled/keep",
    ):
        assert client.post(f"{base}/{path}", json={}).status_code in (404, 405), path
    assert item["id"] in ids(get(client, base, tab="set_aside")), "leaving a mail where it is changes nothing"


def test_the_count_for_today_is_the_handled_mail_that_came_in_on_the_persons_day(app):
    from datetime import timedelta

    from engine import handled

    ws, cfg, store, client, base = app
    both = [r for tab in handled.TABS for r in handled.rows(ws, store, cfg, tab, NOW)]
    newest = max(datetime.fromisoformat(r["received"]) for r in both)
    day_of_it = handled.counts(ws, store, cfg, newest)
    assert 1 <= day_of_it["today"] <= day_of_it["set_aside"] + day_of_it["read"]
    # A few days on, the same mail is still listed but none of it came in today.
    later = handled.counts(ws, store, cfg, newest + timedelta(days=3))
    assert later["today"] == 0 and later["set_aside"] == day_of_it["set_aside"] and later["read"] == day_of_it["read"]
    shown = client.get(f"{base}/handled/counts").json()
    assert set(shown) == {"work", "set_aside", "read", "today"}


def start_acted(tmp_path):
    """A workspace where the assistant recorded a fact from one mail, so the mail was handled with a result."""
    ws, cfg, store = make(
        tmp_path, [mail("lunch", COLLEAGUE, subject="Lunch is moved", body="Lunch moves to one o'clock.", hours=5)]
    )
    result = refresh(ws, store, cfg, "m", NOW)
    answers(
        {
            "summary": "One fact.",
            "ops": [{"op": "fact", "text": "Lunch moves to one", "evidence": {"quote": "Lunch moves to one o'clock."}}],
        }
    )
    for request in result.new:
        process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    if sides.personal_project(store.read(), cfg) is None:
        sides.make_personal(store, cfg)
    store.close()
    created = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(created)
    client.headers["Authorization"] = "Bearer t"
    return ws, cfg, created.state.store, client, cfg.server.base_path.rstrip("/") + "/api"


def handled_snapshot(store):
    (snap,) = [s for s in store.read().list("snapshot") if s.data.get("message")]
    return snap


def test_treat_as_work_is_refused_for_mail_the_assistant_already_handled(tmp_path):
    ws, cfg, store, client, base = start_acted(tmp_path)
    try:
        snap = handled_snapshot(store)
        refused = client.post(f"{base}/handled/{snap.id}/work", json={"read_version": snap.version})
        assert refused.status_code == 409
        assert not [r for r in requests_in(store, "queued")]
    finally:
        store.close()


def test_the_treat_as_correction_undoes_what_was_done_files_it_as_chosen_and_records_a_signal(tmp_path):
    ws, cfg, store, client, base = start_acted(tmp_path)
    try:
        snap = handled_snapshot(store)
        personal = sides.personal_project(store.read(), cfg)
        before = {f.id for f in store.read().list("fact") if not f.data.get("retired")}
        assert before, "the assistant recorded a fact"
        done = client.post(f"{base}/handled/{snap.id}/treat-as", json={"read_version": snap.version, "side": personal})
        assert done.status_code == 200, done.text
        queued = {r.id: r for r in requests_in(store, "queued")}
        assert queued[done.json()["request"]].data["project"] == personal
        undone = [c for c in store.read().list("changeset") if c.data["status"] in ("undone", "partly_undone")]
        assert undone, "what was done with the mail is undone"
        kinds = {s.data["kind"] for s in store.read().list("signal")}
        assert "pulled_back" in kinds
    finally:
        store.close()


def test_a_row_previews_the_kept_message_and_shows_it_whole_and_carries_the_sources_own_link(tmp_path):
    own_link = "https" + "://mail.example.com/mail/u/1/#inbox/abc123"
    body = "First paragraph of the offer.\n\nSecond paragraph.\n\nThird paragraph.\n\nFourth paragraph."
    sale = {**promo("sale-x", SHOP_LIST, 2), "link": own_link}
    plain = promo("sale-y", SHOP_LIST_TWO, 3, "Other Shop")  # a message the source gave no link for
    sale["text"] = f"From: Someone <{SHOP_LIST}>\nSubject: Sale sale-x\n\n{body}"
    ws, cfg, store, client, base = start(tmp_path, [sale, plain])
    try:
        shown = row(get(client, base, tab="set_aside"), "Sale sale-x")
        # Two or three lines (the configured number) of the words, past the header lines; the link is the source's own.
        assert shown["preview"] == [p for p in body.split("\n\n")][: cfg.ui.handled_preview_lines]
        assert shown["link"] == own_link
        whole = client.get(f"{base}/handled/{shown['id']}/message")
        assert whole.status_code == 200, whole.text
        assert "Fourth paragraph." in whole.json()["text"] and whole.json()["link"] == own_link
        # No link from the source means none is made up for it.
        assert row(get(client, base, tab="set_aside"), "Sale sale-y")["link"] is None
        assert client.get(f"{base}/handled/not-a-snapshot/message").status_code == 404
    finally:
        store.close()


def test_the_preview_skips_header_lines_and_keeps_only_lines_with_words():
    from engine.handled import preview_of

    assert preview_of("From: A <a@example.com>\nSubject: Hi\n\n\n  One   two \n\nThree\nFour", 2) == [
        "One two",
        "Three",
    ]
    assert preview_of("Just words\nmore", 3) == ["Just words", "more"]
    assert preview_of("", 3) == []


def test_the_preview_leaves_out_link_addresses_and_the_small_print_of_bulk_mail():
    from engine.handled import has_words, preview_of

    kept = (
        "From: A Shop <news@mailer.example.com>\nTo: someone@example.com\nSubject: A new game\n"
        "Sent as: mailing list\n\n"
        "Get the original game plus every expansion! (e.mailer.example.com/c2/102:6b13142eb23e0a92a20d9dd1:o...)\n"
        "This email was sent to someone@example.com (e.mailer.example.com/c2/102:6b13...)\n"
        "Unsubscribe (d.mailer.example.com/optout/index.php) | Email Preferences (e.mailer.example.com/c2/1...) | "
        "Contact Support (e.mailer.example.com/c2/2...)\n"
        "(e.mailer.example.com/c2/102:6b13142eb23e0a92a20d9dd1:o...)\n"
        "\u00a9 2026 A Shop Inc.\n"
        "You are receiving this because you signed up.\n"
    )
    assert preview_of(kept, 3) == ["Get the original game plus every expansion!"]
    # A message that is only small print has no preview, yet it is not empty: Show the message still shows it whole.
    only = "Unsubscribe (d.mailer.example.com/optout)\nThis email was sent to someone@example.com\n"
    assert preview_of(only, 3) == []
    assert has_words(only)
    assert not has_words("From: A <a@example.com>\n\n\n")


def test_mail_of_a_connection_with_no_side_counts_once_as_not_assigned_never_under_every_side(app):
    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    made = client.post(f"{base}/setup/business", json={"name": BUSINESS_NAME, "kind": "business"})
    assert made.status_code == 200, made.text
    side = made.json()["project"]
    personal = sides.personal_project(store.read(), cfg)
    counted = {c["side"]: c["count"] for c in client.get(f"{base}/waiting").json()["handled"]["sides"]}
    # Six handled mails, from a source that serves no side: the one count is the not-assigned one.
    assert counted == {personal: 0, side: 0, sides.UNASSIGNED: 6}
    assert client.get(f"{base}/setup/business").json()["unassigned"] is True


def test_the_side_of_a_source_is_not_assigned_when_it_serves_none_and_there_is_more_than_one_side(app):
    import yaml

    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    source = cfg.watch.sources[0].id
    # Only Personal: nothing to tell apart, so a source that serves nothing is on no side.
    assert sides.watch_source_side(store.read(), ws.config(env={}), source) is None
    side = sides.set_business(ws, store, cfg, BUSINESS_NAME, kind="business").project
    personal = sides.personal_project(store.read(), cfg)
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))

    def side_now(held):
        config["sources"][0]["sides"] = held
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return sides.watch_source_side(store.read(), ws.config(env={}), source)

    assert side_now([]) == sides.UNASSIGNED
    assert side_now(["PRJ-no-such-side"]) == sides.UNASSIGNED  # a side that is gone serves nothing
    assert side_now([side]) == side
    assert side_now([side, personal]) is None  # several sides: on none alone, shown under each
    assert sides.watch_source_side(store.read(), ws.config(env={}), "no-such-source") is None


def test_watch_source_in_side_is_one_rule_for_a_source_serving_one_several_or_no_side(app):
    import yaml

    from tests.test_sides import BUSINESS_NAME

    ws, cfg, store, client, base = app
    source = cfg.watch.sources[0].id
    view = store.read()
    # One side only: no filter to answer, so a source that serves nothing is shown whatever is asked.
    personal = sides.personal_project(view, cfg)
    assert sides.watch_source_in_side(view, ws.config(env={}), source, personal)
    side = sides.set_business(ws, store, cfg, BUSINESS_NAME, kind="business").project
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))

    def holds(held, choice):
        config["sources"][0]["sides"] = held
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return sides.watch_source_in_side(store.read(), ws.config(env={}), source, choice)

    assert holds([], sides.UNASSIGNED) and not holds([], side) and not holds([], personal)
    assert holds([side], side) and not holds([side], personal) and not holds([side], sides.UNASSIGNED)
    assert holds([side, personal], side) and holds([side, personal], personal)
    assert not holds([side, personal], "PRJ-no-such-side")
    assert not sides.watch_source_in_side(store.read(), ws.config(env={}), "no-such-source", side)


def test_a_link_the_app_will_not_open_is_never_offered_on_a_row_or_in_the_whole_message(app):
    from engine import set_aside

    for link in ("javascript:alert(1)", "data:text/html,<b>x</b>", "/relative/path", "//host-only", "https://", ""):
        assert set_aside.offerable_link(link) is None, link
    assert set_aside.offerable_link(None) is None
    GOOD = "https" + "://mail.example.com/u/1/#a"
    SHOUTED = "HTTP" + "://mail.example.com/x"
    assert set_aside.offerable_link(GOOD) == GOOD
    assert set_aside.offerable_link(SHOUTED) == SHOUTED
    ws, cfg, store, client, base = app
    with store.transaction() as tx:
        for snap in store.read().list("snapshot"):
            tx.update("snapshot", snap.id, {"link": "javascript:alert(1)"}, _engine(), read_version=snap.version)
    shown = [i for tab in ("set_aside", "read") for g in get(client, base, tab=tab)["groups"] for i in g["items"]]
    assert shown and all(i["link"] is None for i in shown)
    whole = client.get(f"{base}/handled/{shown[0]['id']}/message")
    assert whole.status_code == 200 and whole.json()["link"] is None


def test_a_message_with_only_header_lines_says_it_is_empty_and_one_with_words_does_not():
    from engine.handled import preview_of

    assert preview_of("From: a@example.com\nReceived: today", 1) == []
    assert preview_of("From: a@example.com\n\nHello", 1) == ["Hello"]


# ---- S-1265: a preview shows the sender's words, never a link's address ------------------------------------------


WEB = "https" + "://"
TRACKED = f"{WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789?epic_creator_id=585f"


@pytest.mark.parametrize(
    "shape",
    [
        TRACKED,
        f"[{TRACKED}]",
        f"({TRACKED})",
        f"<{TRACKED}>",
        f"[{WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789-\nabcdefghijklmnopqrstuvwxyz0123456789zz]",
        f"[{WEB}click.mailer.shop.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123\nshortend]",
    ],
)
def test_a_preview_leaves_out_an_address_in_any_shape_and_a_row_of_only_addresses_has_none(shape):
    from engine.handled import preview_of

    assert preview_of(f"New spring range is in.\n{shape}\nFree shipping on every order.", 3) == [
        "New spring range is in.",
        "Free shipping on every order.",
    ]
    assert preview_of(shape, 3) == [], "a message of only addresses has no preview"


def test_a_preview_keeps_the_words_around_an_address_and_drops_a_long_unbroken_run():
    from engine.handled import preview_of

    kept = f"Shop the sale ({TRACKED}) today\nabcdefghijklmnopqrstuvwxyz0123456789ABCDEF\nShort-code ok"
    assert preview_of(kept, 5) == ["Shop the sale today", "Short-code ok"]
    assert "http" not in " ".join(preview_of(f"See {TRACKED} and {WEB}other.shop.example/x now", 3))


# ---- S-1266: a sender is the place mail comes from -----------------------------------------------------------------


def place(cfg, *pairs):
    """Rows (newest first) of mail from these (display name, address) pairs, grouped as the list groups them."""
    from engine.handled import assign_senders

    rows = [
        {"item": "mail", "tab": "set_aside", "address": address, "sender": f"{name} <{address}>" if name else address}
        for name, address in pairs
    ]
    assign_senders(rows, cfg)
    return rows


def test_several_addresses_of_one_shop_make_one_sender(app):
    cfg = app[1]
    rows = place(
        cfg,
        ("Corner Shop", "hello@news.corner-shop.example"),
        ("Corner Shop", "deals@corner-shop.example"),
        ("Corner Shop", "orders@mail.corner-shop.example"),
        ("Hilltop Books", "hello@hilltop.example"),
    )
    assert len({r["sender_group"] for r in rows[:3]}) == 1 and rows[3]["sender_group"] != rows[0]["sender_group"]
    assert rows[0]["sender_name"] == "Corner Shop"


def test_one_display_name_never_joins_two_domains_so_a_look_alike_stays_apart(app):
    cfg = app[1]
    rows = place(
        cfg,
        ("Corner Shop", "hello@corner-shop.example"),
        ("Corner Shop", "billing@secure-corner.example"),
        ("Support", "help@book-barn.example"),
        ("Support", "help@corner-shop.example"),
    )
    assert rows[0]["sender_group"] == rows[3]["sender_group"] == "corner-shop.example"
    assert rows[1]["sender_group"] == "secure-corner.example"
    assert rows[2]["sender_group"] == "book-barn.example"


def test_two_people_at_a_free_mail_service_make_two_senders_even_under_one_name(app):
    cfg = app[1]
    from engine import set_aside

    public = sorted(set_aside.shipped_public_domains())[0]
    rows = place(
        cfg, ("A Neighbor", f"first@{public}"), ("A Neighbor", f"second@{public}"), ("Another", f"third@{public}")
    )
    assert len({r["sender_group"] for r in rows}) == 3
    assert rows[0]["sender_name"] == "A Neighbor"


def test_a_workspaces_own_public_mail_service_is_kept_apart_too(app, monkeypatch):
    cfg = app[1]
    monkeypatch.setattr(cfg.watch, "public_mail_domains_extra", ["club-mail.example"])
    rows = place(cfg, ("Ann", "ann@club-mail.example"), ("Ben", "ben@club-mail.example"))
    assert rows[0]["sender_group"] != rows[1]["sender_group"]


def test_a_country_ending_with_a_company_level_keeps_the_company_name(app):
    from engine.handled import registrable_domain

    assert registrable_domain("mail.corner-shop.co.uk") == "corner-shop.co.uk"
    assert registrable_domain("news.corner-shop.example") == "corner-shop.example"
    assert registrable_domain("corner-shop.example") == "corner-shop.example"


def test_each_row_carries_its_sender_and_the_sender_grouping_uses_it(app):
    ws, cfg, store, client, base = app
    first = row(get(client, base, tab="set_aside"), "Sale sale-a")
    assert first["sender_group"] == "first-shop.example" and first["sender_name"] == "First Shop"


def test_the_reason_a_message_was_set_aside_names_the_assistant_by_its_name_or_says_your_assistant(app, monkeypatch):
    from engine.watch import _sorted_reason

    cfg = app[1]
    named = cfg.workspace.assistant_name
    assert named and _sorted_reason(cfg, "sales mail") == f"{named} sorted it as sales mail"
    monkeypatch.setattr(cfg.workspace, "assistant_name", "")
    assert _sorted_reason(cfg, "sales mail") == "your assistant sorted it as sales mail"


def test_a_short_line_after_a_line_with_a_link_stays_in_the_preview():
    from engine.handled import preview_of

    assert preview_of(f"See {WEB}a.example/x for details\nThanks\nMore words here", 3) == [
        "See for details",
        "Thanks",
        "More words here",
    ]
    assert preview_of(f"Your order: {WEB}shop.example/o/1\nYou're all set", 2) == [
        "Your order:",
        "You're all set",
    ]


def test_an_address_wrapped_at_the_end_of_a_long_line_still_goes_with_its_continuation():
    from engine.handled import preview_of

    head = f"Read the whole offer in your browser at {WEB}news.shop.example/campaign/2026/offer?id="
    assert preview_of(head + "\nAbCdEf0123456789\nYour order is ready", 2) == [
        "Read the whole offer in your browser at",
        "Your order is ready",
    ]


def test_bringing_a_set_aside_mail_in_with_a_note_reads_the_note_as_the_persons_words_and_the_mail_as_outside(app):
    """The person's line goes to the assistant as their own guidance; the mail it came with stays outside text."""
    from engine.packet import build

    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    words = "This is about the shop order, keep it."
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"], "note": words})
    assert done.status_code == 200, done.text
    request = store.read().get("request", done.json()["request"])
    assert request.data["person_note"] == words and request.data["origin"] == "input"
    part = build(ws, store, cfg, request.id, datetime.now(UTC).date()).task.request
    assert f'<note from="the person, on bringing this in">\n{words}\n</note>' in part
    # The mail itself is still marked as coming from outside, and the person's words are not inside that block.
    blocks = re.findall(r"<untrusted[^>]*>.*?</untrusted>", part, flags=re.S)
    assert any("sale-a" in b.lower() for b in blocks) and not any(words in b for b in blocks)


def test_bringing_a_set_aside_mail_in_without_a_note_adds_no_note(app):
    ws, cfg, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    done = client.post(f"{base}/handled/{item['id']}/work", json={"read_version": item["version"], "note": "  "})
    assert done.status_code == 200, done.text
    assert not store.read().get("request", done.json()["request"]).data.get("person_note")
