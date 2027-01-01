"""Mail set aside as not work (design 6.5): the matchers, the built-in sorting, the Set aside folder, the person's
corrections and their sender rules, and confirming (which deletes the message's content from the app)."""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config import load_config
from engine.connectors.mailbox import message_item
from engine.learn import is_learning
from engine.storage import WriteContext
from tests.conftest import DEMO_B

NOW = datetime.now(UTC).replace(microsecond=0)
LISTS = "lists.example.com"
SHOP = "shop.example.com"
WORK = "colleague@work.example.com"
OWN = "own-mail.example.com"  # a public mail domain the person adds in the settings
CLUB = "club.example.com"
BUILDS = "builds.example.com"
UNIQUE = "zebra-quartz-marmalade"  # a phrase that is only in the messages under test
#: Everyone else on a message sent to a list: the mail add-on lists the others, never the person.
TO_A_LIST = ["a@example.com", "b@example.com"]


def mail(key, sender, *, bulk=None, categories=(), subject=None, body=None, hours=1, participants=()):
    """A fake source's item that is a mail message from `sender`, received `hours` before NOW."""
    subject = subject or f"Subject of {key}"
    received = (NOW - timedelta(hours=hours)).isoformat()
    return {
        "key": key,
        "title": subject,
        "text": f"From: Someone <{sender}>\nSubject: {subject}\n\n{body or 'Plain words.'}",
        "author": f"Someone <{sender}>",
        "message": {
            "sender": f"Someone <{sender}>",
            "received": received,
            "unread": True,
            "bulk": bulk,
            "categories": list(categories),
            "participants": list(participants),
        },
    }


def make(tmp_path, items, first_run="all", **watch):
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    source = {"id": "m", "connector": "fake", "label": "Inbox", "first_run": first_run, "settings": {"items": items}}
    # These tests are about the rules; the assistant's own sorting has its tests in test_mail_sorting.py.
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": [source], "sorting": "rules", **watch}), encoding="utf-8"
    )
    cfg = load_config(ws.config_dir, env={})
    return ws, cfg, Store(ws.db_path, cfg=cfg)


def requests_in(store, state):
    """The requests for mail items in this state; the assistant's learning from a correction isn't one."""
    return [r for r in store.read().list("request") if r.data["state"] == state and not is_learning(r.data["task"])]


# ---- the matchers --------------------------------------------------------------------------------------------------


def change(sender=None, **message):
    details = {"sender": sender, "bulk": None, "categories": [], **message} if sender or message else None
    return {"source": "m", "key": "k", "title": "t", "now": "", "author": None, "message": details}


def test_bulk_mail_matches_only_a_message_that_says_it_is_bulk():
    from engine.triage import bulk_mail

    assert bulk_mail(change(f"a@{LISTS}", bulk=True), {})
    assert bulk_mail(change(f"a@{LISTS}", bulk=False), {}) is None
    assert bulk_mail(change(f"a@{LISTS}"), {}) is None  # unknown
    assert bulk_mail({**change(), "message": None}, {}) is None


def test_service_category_matches_any_of_the_rules_categories_in_any_case():
    from engine.triage import service_category

    params = {"categories": ["Promotions", "social"]}
    assert service_category(change(categories=["social", "inbox"]), params)
    assert service_category(change(categories=["promotions"]), params)
    assert service_category(change(categories=["updates"]), params) is None
    assert service_category(change(categories=["social"]), {"categories": []}) is None


def test_sender_rule_matches_an_address_or_a_domain_and_its_subdomains_in_any_case():
    from engine.triage import sender_rule

    params = {"senders": ["News@Lists.Example.com"], "domains": ["@Shop.example.com"]}
    assert sender_rule(change(f"Someone <NEWS@{LISTS}>"), params)
    assert sender_rule(change(f"a@{SHOP}"), params)
    assert sender_rule(change(f"a@deals.{SHOP}"), params)  # a domain matches its subdomains
    assert sender_rule(change(f"a@not{SHOP}"), params) is None  # but not a domain that merely ends the same way
    assert sender_rule(change(f"other@{LISTS}"), params) is None
    only_author = {**change(), "author": f"Someone <a@{SHOP}>", "message": {"sender": None}}
    assert sender_rule(only_author, params), "the author is read when the message has no sender"
    from_line = {**change(), "now": f"From: Someone <a@{SHOP}>\n\nHi"}
    assert sender_rule(from_line, params), "the text's From line is the last place the address is read"


def test_a_keep_rule_goes_first_and_wins_over_set_aside_rules_and_the_built_in_sorting(tmp_path):
    from engine.triage import first_match

    items = [change(f"a@{LISTS}", bulk=True)]
    ws, cfg, store = make(
        tmp_path,
        [],
        triage=[
            {"name": "Keep", "kind": "sender-rule", "params": {"senders": [f"a@{LISTS}"]}, "set_aside": "never"},
            {"name": "Lists", "kind": "sender-rule", "params": {"domains": [LISTS]}, "set_aside": "sales"},
        ],
    )
    try:
        assert first_match(store, cfg, items[0]) is None
        other = change(f"b@{LISTS}", bulk=True)
        assert first_match(store, cfg, other)["section"] == "sales"
    finally:
        store.close()


# ---- built in, without a setting to edit ---------------------------------------------------------------------------


def test_a_fresh_workspace_sets_aside_bulk_and_category_mail_with_no_rule_to_write_when_sorting_is_rules_only(tmp_path):
    from engine.storage import Store
    from engine.triage import first_match
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "fresh", git=False)
    cfg = ws.config(env={"COCKPIT__WATCH__SORTING": "rules"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        assert cfg.watch.set_aside_defaults is True and cfg.watch.triage == []
        bulk = first_match(store, cfg, change(f"a@{LISTS}", bulk=True))
        assert bulk["section"] == "sales" and "many people" in bulk["reason"]
        social = first_match(store, cfg, change(f"a@{LISTS}", categories=["social"]))
        assert social["section"] == "sales" and "social" in social["reason"]
        assert first_match(store, cfg, change(f"a@{LISTS}", categories=["primary"])) is None
        assert first_match(store, cfg, change(f"a@{LISTS}", bulk=False)) is None
    finally:
        store.close()


def test_with_the_assistants_sorting_no_built_in_rule_closes_mail_and_each_gives_a_hint(tmp_path):
    from engine.storage import Store
    from engine.triage import built_in_hints, first_match
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "fresh", git=False)
    cfg = ws.config(env={})
    assert cfg.watch.sorting == "ai"
    store = Store(ws.db_path, cfg=cfg)
    try:
        sent_to_many = change(f"a@{LISTS}", bulk=True, participants=["x@example.com", "y@example.com"])
        updates = change(f"a@{LISTS}", bulk=True, categories=["updates"], participants=[])
        social = change(f"a@{LISTS}", categories=["social"])
        code = {**change(f"no-reply@{LISTS}"), "title": "Your verification code is 123456"}
        for case in (sent_to_many, updates, social, code):
            assert first_match(store, cfg, case) is None
        assert any("many people" in h for h in built_in_hints(cfg, sent_to_many))
        assert any("updates" in h for h in built_in_hints(cfg, updates))
        assert any("written to you alone" in h for h in built_in_hints(cfg, updates))
        assert any("social" in h for h in built_in_hints(cfg, social))
        assert any("one-time code" in h for h in built_in_hints(cfg, code))
        assert built_in_hints(cfg, change(f"a@{LISTS}", categories=["primary"])) == []
        off = ws.config(env={"COCKPIT__WATCH__SET_ASIDE_DEFAULTS": "false"})
        assert built_in_hints(off, sent_to_many) == []
    finally:
        store.close()


def test_a_workspace_with_its_own_rules_or_written_earlier_still_sets_aside_bulk_and_category_mail(tmp_path):
    from engine.watch import refresh

    own = [
        {"name": "Spacing", "kind": "cosmetic"},
        {"name": "Scratch", "kind": "name-matches", "params": {"patterns": ["*.tmp"]}},
    ]
    items = [
        mail("bulk", f"a@{LISTS}", bulk=True),
        mail("promo", f"b@{SHOP}", categories=["promotions"]),
        mail("work", WORK),
    ]
    for watch in ({"triage": own}, {}):  # a filled list, and a file with no triage list at all
        ws, cfg, store = make(tmp_path / ("own" if watch else "old"), items, **watch)
        try:
            assert "set_aside_defaults" not in (ws.config_dir / "watch.yaml").read_text(encoding="utf-8")
            result = refresh(ws, store, cfg, "m", NOW)
            sections = {
                store.read().get("source", store.read().get("request", r).data["source"]).data["title"]: store.read()
                .get("request", r)
                .data.get("set_aside")
                for r in result.new
            }
            assert sections["Subject of bulk"]["section"] == "sales"
            assert sections["Subject of promo"]["section"] == "sales"
            assert sections["Subject of work"] is None
        finally:
            store.close()


def sorted_as(tmp_path, one, **watch):
    """What the rules and the built-in sorting make of one mail change: its section and rule, or None."""
    from engine.triage import first_match

    ws, cfg, store = make(tmp_path, [], **watch)
    try:
        found = first_match(store, cfg, one)
        return (found["section"], found["rule"]) if found else None
    finally:
        store.close()


def test_bulk_mail_from_a_notification_sender_or_in_the_updates_category_is_an_automated_notice_not_sales(tmp_path):
    """A build failure or an account notice sent with list headers is a notice. A newsletter, and anything the mail
    service files under promotions or social, stays sales."""
    notice = ("notices", "Automated notices")
    failure = {
        **change(f"notifications@{BUILDS}", bulk=True, participants=TO_A_LIST),
        "title": "Build failed on the main branch",
    }
    assert sorted_as(tmp_path / "a", failure) == notice
    # An automated sender that is not named "notifications": the other words of the setting count the same.
    assert sorted_as(tmp_path / "b", change(f"no-reply@{BUILDS}", bulk=True, participants=TO_A_LIST)) == notice
    # A sender the setting doesn't name, but the mail service files it under updates.
    assert (
        sorted_as(tmp_path / "c", change(f"ci@{BUILDS}", bulk=True, categories=["updates"], participants=TO_A_LIST))
        == notice
    )
    # Sales stay sales: a newsletter, and promotions or social, even from a notification sender.
    assert sorted_as(tmp_path / "d", change(f"news@{LISTS}", bulk=True)) == ("sales", "Bulk mail")
    assert sorted_as(tmp_path / "e", change(f"news@{LISTS}", categories=["promotions"])) == (
        "sales",
        "Promotions and social",
    )
    assert sorted_as(tmp_path / "f", change(f"notifications@{SHOP}", bulk=True, categories=["promotions"])) == (
        "sales",
        "Bulk mail",
    )
    assert sorted_as(tmp_path / "g", change(f"notifications@{SHOP}", bulk=True, categories=["social"])) == (
        "sales",
        "Bulk mail",
    )
    assert sorted_as(tmp_path / "h", change(f"ci@{BUILDS}", bulk=True, categories=["social", "updates"])) == (
        "sales",
        "Bulk mail",
    )


def test_a_notification_that_is_not_bulk_and_mail_the_service_files_under_updates_alone_stay_with_the_assistant(
    tmp_path,
):
    assert sorted_as(tmp_path / "a", change(f"notifications@{BUILDS}", bulk=False)) is None
    assert sorted_as(tmp_path / "b", change(f"notifications@{BUILDS}")) is None
    assert sorted_as(tmp_path / "c", change(f"ci@{BUILDS}", categories=["updates"])) is None
    assert sorted_as(tmp_path / "d", change(f"ci@{BUILDS}", bulk=False, categories=["updates"])) is None


def test_a_bill_sent_in_bulk_from_a_notification_sender_is_still_kept_and_so_is_mail_a_keep_rule_names(tmp_path):
    bill = {**change(f"notifications@{BUILDS}", bulk=True), "title": "Your statement is ready"}
    assert sorted_as(tmp_path / "a", bill) is None
    keep = [
        {
            "name": "Keep",
            "kind": "sender-rule",
            "params": {"senders": [f"notifications@{BUILDS}"]},
            "set_aside": "never",
        }
    ]
    assert sorted_as(tmp_path / "b", change(f"notifications@{BUILDS}", bulk=True), triage=keep) is None


def test_with_automated_notices_off_or_the_built_in_sorting_off_bulk_notifications_go_the_old_way(tmp_path):
    one = change(f"notifications@{BUILDS}", bulk=True, participants=TO_A_LIST)
    assert sorted_as(tmp_path / "a", one, automated_mail={"set_aside": False}) == ("sales", "Bulk mail")
    assert sorted_as(tmp_path / "b", one, set_aside_defaults=False) is None
    # The person's own sender words decide what an automated sender is.
    own = {"senders": ["alerts"]}
    assert sorted_as(tmp_path / "c", one, automated_mail=own) == ("sales", "Bulk mail")
    assert sorted_as(
        tmp_path / "d", change(f"alerts@{BUILDS}", bulk=True, participants=TO_A_LIST), automated_mail=own
    ) == (
        "notices",
        "Automated notices",
    )


def test_a_build_failure_sent_in_bulk_is_set_aside_as_a_notice_when_the_mail_is_read(tmp_path):
    from engine.watch import refresh

    items = [
        mail(
            "ci",
            f"notifications@{BUILDS}",
            bulk=True,
            subject="Build failed on the main branch",
            participants=TO_A_LIST,
        ),
        mail("news", f"a@{LISTS}", bulk=True),
        mail("promo", f"notifications@{SHOP}", bulk=True, categories=["promotions"]),
        mail("work", WORK),
    ]
    ws, cfg, store = make(tmp_path, items)
    try:
        result = refresh(ws, store, cfg, "m", NOW)
        sections = {
            store.read().get("source", store.read().get("request", r).data["source"]).data["title"]: store.read()
            .get("request", r)
            .data.get("set_aside")
            for r in result.new
        }
        assert sections["Build failed on the main branch"]["section"] == "notices"
        assert sections["Subject of news"]["section"] == "sales"
        assert sections["Subject of promo"]["section"] == "sales"
        assert sections["Subject of work"] is None
    finally:
        store.close()


def test_the_set_aside_count_is_what_the_folder_holds_so_a_confirmed_item_is_not_in_it(tmp_path):
    """Came in's "N set aside" opens the Set aside folder, so it counts what that folder lists: an item the person
    confirmed has left the folder (and is later deleted down to a marker) and is no longer counted."""
    from engine import today
    from engine.set_aside import confirm_items, folder, purge

    items = [mail("bulk", f"a@{LISTS}", bulk=True), mail("social", f"b@{SHOP}", categories=["social"])]
    ws, cfg, store = make(tmp_path, items)
    try:
        from engine.watch import refresh

        refresh(ws, store, cfg, "m", NOW)
        assert today.arrived(store, cfg, NOW).set_aside == 2 == len(folder(ws, store, cfg))
        first = next(s.id for s in store.read().list("snapshot") if s.data["key"] == "bulk")
        confirm_items(store, [first], NOW)
        assert today.arrived(store, cfg, NOW).set_aside == 1 == len(folder(ws, store, cfg))
        assert purge(ws, store, [first]) == 1
        assert today.arrived(store, cfg, NOW).set_aside == 1 == len(folder(ws, store, cfg))
    finally:
        store.close()


def test_the_setting_turns_the_built_in_sorting_off(tmp_path):
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail("bulk", f"a@{LISTS}", bulk=True)], set_aside_defaults=False)
    try:
        result = refresh(ws, store, cfg, "m", NOW)
        assert store.read().get("request", result.new[0]).data["state"] == "queued"
    finally:
        store.close()


# ---- set aside: no request for the assistant, no AI call, counted apart --------------------------------------------


def test_a_bulk_item_is_set_aside_with_nothing_queued_and_no_ai_call(tmp_path):
    from engine import today
    from engine.watch import refresh

    items = [
        mail("bulk", f"a@{LISTS}", bulk=True),
        mail("social", f"b@{SHOP}", categories=["social"]),
        mail("work", WORK),
    ]
    ws, cfg, store = make(tmp_path, items)
    try:
        result = refresh(ws, store, cfg, "m", NOW)
        assert len(result.new) == 3
        assert len(requests_in(store, "queued")) == 1  # only the work mail
        done = [r for r in requests_in(store, "done") if r.data.get("set_aside")]
        assert {r.data["set_aside"]["section"] for r in done} == {"sales"} and len(done) == 2
        assert not any(r.data.get("auto_closed") for r in done), "set-aside mail isn't under Auto-closed"
        assert not store.read().has("run") and not store.read().has("signal")
        inbox = today.arrived(store, cfg, NOW)
        assert [a.title for a in inbox.items] == ["Subject of work"]
        assert inbox.set_aside == 2 and inbox.left_out == 0
        snaps = {s.data["key"]: s.data for s in store.read().list("snapshot")}
        assert snaps["bulk"]["set_aside"]["section"] == "sales" and snaps["bulk"]["closed_by"] is None
        assert snaps["bulk"]["message"]["bulk"] is True and snaps["social"]["message"]["categories"] == ["social"]
    finally:
        store.close()


def test_a_second_read_of_unchanged_mail_does_nothing_new(tmp_path):
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail("bulk", f"a@{LISTS}", bulk=True)])
    try:
        refresh(ws, store, cfg, "m", NOW)
        again = refresh(ws, store, cfg, "m", NOW + timedelta(minutes=5))
        assert again.new == [] and again.changed == []
        assert len(store.read().list("request")) == 1
    finally:
        store.close()


def test_the_mailbox_connector_fills_bulk_from_the_headers():
    plain = (
        b"Message-ID: <a@x.example.com>\nFrom: A <a@x.example.com>\nDate: Tue, 05 Mar 2030 09:15:00 +0000\n"
        b"Subject: Hi\n\nBody"
    )
    assert message_item(plain).message.bulk is False
    unsubscribe = plain.replace(b"Subject: Hi", b"List-Unsubscribe: <mailto:u@x.example.com>\nSubject: Hi")
    assert message_item(unsubscribe).message.bulk is True
    team = plain.replace(b"Subject: Hi", b"List-Id: The team <team.x.example.com>\nSubject: Hi")
    assert message_item(team).message.bulk is False  # a colleague writing to the team's list is no sales mail
    for precedence in (b"bulk", b"List", b"LIST", b"junk"):
        marked = plain.replace(b"Subject: Hi", b"Precedence: " + precedence + b"\nSubject: Hi")
        assert message_item(marked).message.bulk is True
    junk = plain.replace(b"Subject: Hi", b"Precedence: first-class\nSubject: Hi")
    assert message_item(junk).message.bulk is False


# ---- the folder, corrections and rules through the screens' routes -------------------------------------------------


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    items = [
        mail("bulk", f"a@{LISTS}", bulk=True, body=f"Big sale {UNIQUE}"),
        mail("social", f"b@{SHOP}", categories=["social"]),
        mail("work", WORK),
    ]
    ws, cfg, store = make(tmp_path, items)
    store.close()
    created = create_app(ws, cfg, "t", start_worker=False)
    client = TestClient(created)
    client.headers["Authorization"] = "Bearer t"
    base = cfg.server.base_path.rstrip("/") + "/api"
    yield ws, cfg, created.state.store, client, base
    created.state.store.close()


def read(ws, store):
    from engine.watch import refresh

    return refresh(ws, store, load_config(ws.config_dir, env={}), "m", NOW)


def fingerprint(client, base):
    return client.get(f"{base}/settings").json()["fingerprint"]


def folder(client, base):
    return client.get(f"{base}/set-aside").json()


def test_the_folder_lists_what_was_set_aside_with_its_sender_and_reason(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    listing = folder(client, base)
    assert {i["title"] for i in listing["items"]} == {"Subject of bulk", "Subject of social"}
    bulk = next(i for i in listing["items"] if i["title"] == "Subject of bulk")
    assert bulk["section"] == "sales" and bulk["source"] == "Inbox" and "many people" in bulk["reason"]
    assert bulk["address"] == f"a@{LISTS}" and bulk["domain"] == LISTS
    came_in = client.get(f"{base}/today/arrived").json()
    assert came_in["set_aside"] == 2 and [i["title"] for i in came_in["items"]] == ["Subject of work"]
    changes = client.get(f"{base}/changes").json()
    assert [c for c in changes if "bulk" in str(c["source_title"] or "")] == [], "not listed under What changed"


def test_this_is_work_hands_it_in_records_a_pulled_back_signal_and_shows_it_in_came_in(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    item = next(i for i in folder(client, base)["items"] if i["title"] == "Subject of bulk")
    stale = client.post(f"{base}/set-aside/{item['id']}/work", json={"read_version": item["version"] + 5})
    assert stale.status_code == 409
    assert client.post(f"{base}/set-aside/{item['id']}/work", json={"read_version": item["version"]}).status_code == 200
    queued = [r for r in requests_in(store, "queued") if r.data["source"]]
    assert len(queued) == 2 and all(not r.data.get("set_aside") for r in queued)
    signals = [s for s in store.read().list("signal") if s.data["kind"] == "pulled_back"]
    assert len(signals) == 1 and signals[0].data["note"] == "The person marked this message as work."
    assert {i["title"] for i in folder(client, base)["items"]} == {"Subject of social"}
    came_in = client.get(f"{base}/today/arrived").json()
    assert came_in["set_aside"] == 1 and {i["title"] for i in came_in["items"]} == {
        "Subject of work",
        "Subject of bulk",
    }


def test_this_is_work_hands_in_mail_that_was_set_aside_before_it_was_ever_handed_in(tmp_path):
    from engine.watch import hand_in_snapshot, refresh

    ws, cfg, store = make(tmp_path, [mail("old", f"a@{LISTS}", bulk=True, hours=500)], first_run="recent")
    try:
        assert refresh(ws, store, cfg, "m", NOW).outcome == "baseline"
        assert store.read().list("request") == []
        snap = store.read().list("snapshot")[0]
        assert snap.data["set_aside"]["section"] == "sales"
        assert hand_in_snapshot(ws, store, cfg, snap.id, NOW)
        assert len(requests_in(store, "queued")) == 1
    finally:
        store.close()


def test_set_aside_by_hand_closes_a_waiting_request_and_put_back_restores_it(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    work = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    waiting = requests_in(store, "queued")
    assert len(waiting) == 1
    done = client.post(f"{base}/mail/{work.id}/set-aside", json={"section": "personal"})
    assert done.json()["address"] == WORK and done.json()["domain"] == "work.example.com"
    assert requests_in(store, "queued") == []
    closed = store.read().get("request", waiting[0].id).data
    assert closed["state"] == "done" and closed["set_aside"]["from_state"] == "queued"
    assert {i["section"] for i in folder(client, base)["items"]} == {"sales", "personal"}
    assert store.read().get("snapshot", work.id).data["set_aside"]["section"] == "personal"
    version = done.json()["version"]
    assert client.post(f"{base}/set-aside/{work.id}/put-back", json={"read_version": version}).status_code == 200
    assert [r.id for r in requests_in(store, "queued")] == [waiting[0].id]
    signals = store.read().list("signal")
    assert len(signals) == 1, "putting it back as an undo is not a correction of the rules"


def test_set_aside_by_hand_records_a_set_aside_signal_and_putting_it_back_records_none(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    work = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    waiting = requests_in(store, "queued")[0]
    done = client.post(f"{base}/mail/{work.id}/set-aside", json={"section": "personal"}).json()
    signals = store.read().list("signal")
    assert [(s.data["kind"], s.data["refs"]) for s in signals] == [("set_aside", [waiting.id])]
    assert signals[0].data["note"].startswith("personal") and "rule" in signals[0].data["note"]
    # Nothing was waiting for an item a rule had set aside, so the signal refers to the message.
    bulk = next(s for s in store.read().list("snapshot") if s.data["key"] == "bulk")
    assert client.post(f"{base}/mail/{bulk.id}/set-aside", json={"section": "personal"}).status_code == 200
    again = store.read().list("signal")[-1].data
    assert again["kind"] == "set_aside" and again["refs"] == [bulk.id]
    version = done["version"]
    assert client.post(f"{base}/set-aside/{work.id}/put-back", json={"read_version": version}).status_code == 200
    assert len(store.read().list("signal")) == 2


def test_learning_reads_requests_and_snapshots_only_through_a_guard_that_leaves_out_set_aside_ones(app):
    from engine.set_aside import learnable

    ws, cfg, store, client, base = app
    read(ws, store)
    keys = lambda: {s.data["key"] for s in learnable(store.read(), "snapshot")}  # noqa: E731
    assert keys() == {"work"}, "mail a rule set aside is left out"
    assert {r.id for r in learnable(store.read(), "request")} == {
        r.id for r in store.read().list("request") if not r.data.get("set_aside")
    }
    work = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    client.post(f"{base}/mail/{work.id}/set-aside", json={"section": "personal"})
    assert keys() == set(), "mail the person set aside is left out, with the request it closed"
    assert all(not r.data.get("set_aside") for r in learnable(store.read(), "request"))
    assert len(learnable(store.read(), "request")) < len(store.read().list("request"))
    version = store.read().get("snapshot", work.id).version
    client.post(f"{base}/set-aside/{work.id}/put-back", json={"read_version": version})
    assert keys() == {"work"}
    with pytest.raises(ValueError):
        learnable(store.read(), "signal")


def test_a_confirmed_set_asides_redaction_matches_its_original_when_two_histories_are_compared(app):
    from engine.handover import _local_ledger as ledger_of
    from engine.handover import apply_redactions, backup_local, compare
    from engine.set_aside import confirm_items, purge

    class Computer:  # what the comparison reads of a workspace: where its database is
        def __init__(self, db_path):
            self.db_path = db_path

    ws, cfg, store, client, base = app
    read(ws, store)
    ids = [i["id"] for i in folder(client, base)["items"]]
    confirm_items(store, ids)
    other = Computer(backup_local(ws, "other"))  # the other computer, before the content was deleted
    assert purge(ws, store, ids) == 2
    deleted, original = ledger_of(ws), ledger_of(other)
    assert deleted[: len(original)] != original, "the deletion rewrote earlier entries, so a plain comparison fails"
    assert compare(original, deleted) == "folder_newer" and compare(deleted, original) == "newer_here"
    # Work done apart is still a divergence.
    store.close()
    extra = sqlite3.connect(other.db_path)
    extra.execute("UPDATE ledger SET actor = 'someone' WHERE seq = (SELECT MAX(seq) FROM ledger)")
    extra.commit()
    extra.close()
    assert compare(ledger_of(other), deleted) == "diverged"
    assert apply_redactions([], []) == ([], [])


def test_a_rule_written_by_the_corrections_route_applies_to_the_next_matching_item(app):
    ws, cfg, store, client, base = app
    read(ws, store)
    work = next(s for s in store.read().list("snapshot") if s.data["key"] == "work")
    client.post(f"{base}/mail/{work.id}/set-aside", json={"section": "sales"})
    saved = client.post(
        f"{base}/watch/sorting",
        json={"fingerprint": fingerprint(client, base), "choice": "sales", "senders": [WORK], "domains": []},
    )
    assert saved.status_code == 200 and saved.json()["needs_restart"] is False
    rules = load_config(ws.config_dir, env={}).watch.triage
    assert [(r.name, r.set_aside, r.params) for r in rules] == [
        ("Sales mail you set aside", "sales", {"senders": [WORK]})
    ]
    # The next mail from that sender, which says nothing about itself, is set aside as sales mail.
    settings = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    settings["sources"][0]["settings"]["items"].append(mail("later", WORK, hours=0))
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    read(ws, store)
    later = next(s for s in store.read().list("snapshot") if s.data["key"] == "later")
    assert later.data["set_aside"]["section"] == "sales" and "colleague" in later.data["set_aside"]["reason"]
    assert len(requests_in(store, "queued")) == 0
    # Undo, as the screen does: the settings go back as they were.
    change = saved.json()["changes"][0]
    undone = client.post(
        f"{base}/settings",
        json={"changes": {change["key"]: change["before"]}, "reset": [], "fingerprint": fingerprint(client, base)},
    )
    assert undone.status_code == 200 and load_config(ws.config_dir, env={}).watch.triage == []


def test_a_keep_rule_from_this_is_work_always_goes_first_and_beats_the_built_in_sorting(app):
    ws, cfg, store, client, base = app
    for choice, sender in (("sales", f"x@{SHOP}"), ("never", f"a@{LISTS}"), ("notices", f"y@{SHOP}")):
        body = {"fingerprint": fingerprint(client, base), "choice": choice, "senders": [sender], "domains": []}
        assert client.post(f"{base}/watch/sorting", json=body).status_code == 200
    rules = load_config(ws.config_dir, env={}).watch.triage
    assert [r.set_aside for r in rules] == ["never", "notices", "sales"]
    read(ws, store)
    kept = next(s for s in store.read().list("snapshot") if s.data["key"] == "bulk")
    assert kept.data["set_aside"] is None, "the bulk mail from a kept sender stays with the assistant"
    assert len(requests_in(store, "queued")) == 2  # the kept sender's mail and the work mail
    # Moving a sender to another choice takes it out of the first.
    body = {"fingerprint": fingerprint(client, base), "choice": "sales", "senders": [f"y@{SHOP}"], "domains": []}
    client.post(f"{base}/watch/sorting", json=body)
    rules = load_config(ws.config_dir, env={}).watch.triage
    assert [r.set_aside for r in rules] == ["never", "sales"] and rules[1].params["senders"] == [
        f"x@{SHOP}",
        f"y@{SHOP}",
    ]


# ---- confirming: learn the sender, then delete the content ---------------------------------------------------------


def confirm(ws, store, ids):
    """Confirm these messages as rightly set aside, then delete what is due (the engine's own steps)."""
    from engine.set_aside import confirm_items, purge_due

    confirm_items(store, ids)
    purge_due(ws, store, load_config(ws.config_dir, env={}))


# ---- no rule for a whole public mail domain -----------------------------------------------------------------------


def public_domain():
    """A domain from the shipped list of public mail domains."""
    from engine.set_aside import shipped_public_domains

    return sorted(shipped_public_domains())[0]


def add_items(ws, items):
    settings = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    settings["sources"][0]["settings"]["items"] += items
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")


def test_a_public_mail_domain_is_the_shipped_list_plus_the_persons_own_and_matches_exactly(tmp_path):
    from engine.set_aside import is_public_domain, offerable_domain

    ws, cfg, store = make(tmp_path, [], public_mail_domains_extra=[OWN.upper()])
    store.close()
    shipped = public_domain()
    own = [OWN]
    assert is_public_domain(shipped, cfg) and is_public_domain(shipped.upper(), cfg)
    assert is_public_domain(f"@{shipped}", cfg)
    assert is_public_domain(own[0], cfg), "a domain from the setting counts"
    assert not is_public_domain(LISTS, cfg) and not is_public_domain("", cfg)
    assert not is_public_domain(f"team.{shipped}", cfg), "a subdomain is not the listed domain"
    assert offerable_domain(f"a@{shipped}", cfg) is None and offerable_domain(f"a@{own[0]}", cfg) is None
    assert offerable_domain(f"a@{LISTS}", cfg) == LISTS and offerable_domain("no-address", cfg) is None


@pytest.mark.parametrize(
    "ending", ["ca", "de", "fr", "it", "es", "nl", "jp", "com", "net", "co.uk", "com.br", "com.au", "co.za", "com.mx"]
)
def test_every_listed_service_is_public_under_every_country_ending_and_nothing_else_is(tmp_path, ending):
    """The regional names of the services that run the same free mail under many countries are public as a family; a
    company's own domain that only starts with such a name, or a subdomain, is not."""
    from engine.set_aside import is_public_domain, shipped_public_families

    ws, cfg, store = make(tmp_path, [])
    store.close()
    families = sorted(shipped_public_families())
    assert len(families) >= 5
    for name in families:
        assert is_public_domain(f"{name}.{ending}", cfg), f"{name}.{ending}"
        assert is_public_domain(f"{name.upper()}.{ending}", cfg)
        assert not is_public_domain(f"team.{name}.{ending}", cfg), "a subdomain is not the service"
        assert not is_public_domain(f"{name}corp.{ending}", cfg), "a name that only starts with the service's"
        assert not is_public_domain(f"{name}.{LISTS}", cfg), "a company's domain under the name"
        assert not is_public_domain(f"{name}.{ending}.{ending}.{ending}", cfg), "more than two parts after the name"


def test_the_private_relay_services_are_public_domains(tmp_path):
    """An address at a relay forwards to someone's own mailbox, so anyone may have one there."""
    from engine.set_aside import _shipped, is_public_domain

    ws, cfg, store = make(tmp_path, [])
    store.close()
    shipped = _shipped()["domains"]
    relays = shipped[shipped.index(next(d for d in shipped if d.startswith("duck"))) :]
    assert len(relays) >= 10
    assert all(is_public_domain(d, cfg) for d in relays)


def test_a_set_aside_row_and_this_is_work_offer_no_domain_for_a_public_domain(app):
    ws, cfg, store, client, base = app
    add_items(ws, [mail("personal", f"friend@{public_domain()}", bulk=True)])
    read(ws, store)
    rows = {i["address"]: i for i in folder(client, base)["items"]}
    friend = rows[f"friend@{public_domain()}"]
    assert friend["domain"] is None and friend["address"], "only the sender rule is offered"
    assert rows[f"a@{LISTS}"]["domain"] == LISTS, "a company sender still offers both"
    work = client.post(f"{base}/set-aside/{friend['id']}/work", json={"read_version": friend["version"]}).json()
    assert work["domain"] is None and work["address"] == friend["address"]
    by_hand = client.post(f"{base}/mail/{friend['id']}/set-aside", json={"section": "personal"}).json()
    assert by_hand["domain"] is None and by_hand["address"] == friend["address"]


def test_a_domain_rule_for_a_public_domain_is_refused_in_plain_words_and_nothing_is_saved(app):
    ws, cfg, store, client, base = app
    own = OWN
    settings = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({**settings, "public_mail_domains_extra": [own]}), encoding="utf-8"
    )

    def save(domains):
        body = {"fingerprint": fingerprint(client, base), "choice": "sales", "senders": [], "domains": domains}
        return client.post(f"{base}/watch/sorting", json=body)

    for domain in (public_domain(), f"@{public_domain().upper()}", own):
        refused = save([SHOP, domain])
        assert refused.status_code == 400
        words = refused.json()["detail"]
        assert domain.lstrip("@").lower() in words.lower() and "sender" in words
        assert "watch" not in words and ".yaml" not in words and "_" not in words
    assert load_config(ws.config_dir, env={}).watch.triage == [], "the stale screen wrote nothing"
    assert save([SHOP]).status_code == 200, "a company domain is still saved"
    # A domain the person adds to the setting is refused at once, with no restart.
    settings = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    settings["public_mail_domains_extra"] = [own, LISTS]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    assert save([LISTS]).status_code == 400


def all_text(ws):
    """Everything the app holds as text: the whole database and every file outside the history and the settings (the
    stand-in source keeps its fake mailbox in its settings, as a real one keeps it in the mailbox)."""
    conn = sqlite3.connect(ws.db_path)
    dump = "\n".join(conn.iterdump())
    conn.close()
    files = "\n".join(
        p.read_bytes().decode("utf-8", "replace")
        for p in ws.root.rglob("*")
        if p.is_file()
        and ".git" not in p.parts
        and ws.config_dir not in p.parents
        and p != ws.db_path
        and not p.name.startswith(ws.db_path.name)
    )
    return dump + "\n" + files


def test_after_the_undo_time_no_text_of_a_confirmed_message_remains_and_it_is_never_handed_in_again(app):
    ws, cfg, store, client, base = app
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {**yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8")), "set_aside_keep_seconds": 60}
        ),
        encoding="utf-8",
    )
    read(ws, store)
    assert UNIQUE in all_text(ws)
    ids = [i["id"] for i in folder(client, base)["items"]]
    confirm(ws, store, ids)
    # Within the undo time the copy is held, but the messages are gone from the folder.
    assert folder(client, base)["items"] == [] and UNIQUE in all_text(ws)
    from engine.set_aside import purge_due

    assert purge_due(ws, store, load_config(ws.config_dir, env={}), NOW) == 0
    later = datetime.now(UTC) + timedelta(seconds=61)
    assert purge_due(ws, store, load_config(ws.config_dir, env={}), later) == 2
    text = all_text(ws)
    assert UNIQUE not in text and "Subject of bulk" not in text and "Subject of social" not in text
    marker = next(s for s in store.read().list("snapshot") if s.data["key"] == "bulk").data
    assert marker["deleted"] is True and marker["title"] == "" and marker["content_hash"] == ""
    assert marker["message"]["sender"] == f"a@{LISTS}" and marker["set_aside"] == {
        "section": "sales",
        "rule": "Bulk mail",
    }
    assert folder(client, base)["deleted"] == 2
    # The ledger keeps that the content was removed, and by whom, but not the content.
    entries = [e for e in store.read().ledger(kind="snapshot", record_id=marker["id"]) if e["field"] == "title"]
    assert entries and all(e["before"] is None and e["after"] is None for e in entries)
    assert any(e["op"] == "set_aside.delete" for e in entries)
    # The next read finds the same message and doesn't hand it in again, or bring it back.
    again = read(ws, store)
    assert again.new == [] and again.changed == []
    assert folder(client, base)["items"] == []


def test_with_no_wait_a_confirmed_message_is_deleted_at_once(app):
    ws, cfg, store, client, base = app
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump(
            {**yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8")), "set_aside_keep_seconds": 0}
        ),
        encoding="utf-8",
    )
    read(ws, store)
    ids = [i["id"] for i in folder(client, base)["items"]]
    confirm(ws, store, ids)
    assert UNIQUE not in all_text(ws) and folder(client, base)["deleted"] == 2


def test_the_sorting_rules_module_keeps_one_rule_per_choice():
    from engine.sorting_rules import with_sender_rules

    rules = with_sender_rules(
        [{"name": "Other", "kind": "cosmetic"}], "sales", ["A@x.example.com", "a@x.example.com"], []
    )
    assert [r["name"] for r in rules] == ["Sales mail you set aside", "Other"]
    assert rules[0]["params"] == {"senders": ["a@x.example.com"]}
    rules = with_sender_rules(rules, "never", ["a@x.example.com"], [])
    assert [r.get("set_aside") for r in rules] == ["never", None], "the emptied sales rule goes"
    with pytest.raises(ValueError):
        with_sender_rules(rules, "work", ["a@x.example.com"], [])


# ---- a notice to the person alone, whatever the add-on lists in `participants` (S-0519) ----


def test_a_notice_the_add_on_lists_no_one_on_is_to_the_person_alone_and_comes_through(tmp_path):
    """The add-on lists everyone else on a message, never the person, so a notice written to the person alone has no
    participants. It is filed under updates or sent from a no-reply address; either way it is not set aside."""
    filed = change(f"ci@{BUILDS}", bulk=True, categories=["updates"], participants=[])
    no_reply = change(f"no-reply@{BUILDS}", bulk=True, participants=[])
    unsaid = change(f"no-reply@{BUILDS}", bulk=True)
    assert sorted_as(tmp_path / "a", filed) is None
    assert sorted_as(tmp_path / "b", no_reply) is None
    assert sorted_as(tmp_path / "c", unsaid) is None
    # One other address on it reads the same, for a service that lists the person.
    assert (
        sorted_as(tmp_path / "d", change(f"ci@{BUILDS}", bulk=True, categories=["updates"], participants=[WORK]))
        is None
    )


def test_the_same_notice_with_two_other_people_on_it_is_still_set_aside_and_a_promotions_mailing_stays_sales(tmp_path):
    two = ["a@example.com", "Bee <b@example.com>"]
    assert sorted_as(tmp_path / "a", change(f"ci@{BUILDS}", bulk=True, categories=["updates"], participants=two)) == (
        "notices",
        "Automated notices",
    )
    sales = change(f"no-reply@{SHOP}", bulk=True, categories=["promotions"], participants=[])
    assert sorted_as(tmp_path / "b", sales) == ("sales", "Bulk mail")


def test_a_notice_to_the_person_alone_is_read_and_handed_to_the_assistant_not_filed_as_handled(tmp_path):
    from engine.watch import refresh

    items = [
        mail("site", f"no-reply@{BUILDS}", bulk=True, categories=["updates"], subject="Some fixes failed on your site"),
        mail("digest", f"no-reply@{LISTS}", bulk=True, subject="Your weekly digest"),
    ]
    ws, cfg, store = make(tmp_path, items)
    try:
        result = refresh(ws, store, cfg, "m", NOW)
        view = store.read()
        by_title = {
            view.get("source", view.get("request", r).data["source"]).data["title"]: view.get("request", r)
            for r in result.new
        }
        assert set(by_title) == {"Some fixes failed on your site", "Your weekly digest"}
        assert all(not r.data.get("set_aside") for r in by_title.values())
        assert all(r.data["state"] == "queued" for r in by_title.values())
    finally:
        store.close()


# ---- set-aside mail nobody confirmed is deleted with its days (S-1450) -----------------------------------------------


def test_the_text_of_set_aside_mail_goes_with_its_days_and_the_row_stays_and_says_so(tmp_path):
    """Nobody confirms anything: when the days are over the words of the mail are gone from the database, its history
    and the kept files, the item's row stays as a marker that says it aged out (which is nobody's yes), and the next
    read neither hands the mail in nor brings it back."""
    from engine import closes, handled
    from engine.set_aside import deleted_count, purge_due
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail("bulk", f"a@{LISTS}", bulk=True), mail("work", WORK)])
    try:
        refresh(ws, store, cfg, "m", NOW)
        days = cfg.watch.handled_keep_days
        assert purge_due(ws, store, cfg, NOW + timedelta(days=days - 1)) == 0
        assert "Subject of bulk" in all_text(ws)
        late = NOW + timedelta(days=days, minutes=1)
        assert handled.listing(ws, store, cfg, "set_aside", "reason", "", late)["counts"]["set_aside"] == 0
        assert purge_due(ws, store, cfg, late) == 1 == deleted_count(store)
        text = all_text(ws)
        assert "Subject of bulk" not in text and "Subject of work" in text
        row = next(s for s in store.read().list("snapshot") if s.data["key"] == "bulk").data
        assert row["deleted"] and not row["content_hash"]
        assert row["set_aside"]["aged_out_at"] == late.isoformat() and row["set_aside"]["rule"] == "Bulk mail"
        assert [c.silent for c in closes.collect(store.read()) if c.kind == "set_aside"] == [True]
        written = [e for e in store.read().ledger(kind="snapshot") if e["op"] == "set_aside.delete"]
        assert written and {e["actor"] for e in written} == {"engine"}
        again = refresh(ws, store, cfg, "m", late)
        assert again.new == [] and again.changed == []
        assert purge_due(ws, store, cfg, late) == 0
    finally:
        store.close()


def test_mail_set_aside_after_something_was_recorded_from_it_keeps_the_text_that_is_cited(tmp_path):
    from engine.set_aside import purge_due, set_aside_item
    from engine.watch import refresh

    ws, cfg, store = make(tmp_path, [mail("work", WORK)])
    try:
        made = refresh(ws, store, cfg, "m", NOW).new[0]
        context = WriteContext("engine", "trusted", "test")
        with store.transaction() as tx:
            cs = tx.create(
                "changeset",
                {
                    "request": made,
                    "trust": "untrusted",
                    "summary": "A to-do",
                    "status": "applied",
                    "created_at": NOW.isoformat(),
                    "ops": [{"op": "note"}],
                },
                context,
            )
            request = tx.get("request", made)
            tx.update("request", made, {"state": "done", "changeset": cs.id}, context, read_version=request.version)
        (snap,) = store.read().list("snapshot")
        set_aside_item(store, snap.id, "sales", NOW)
        assert purge_due(ws, store, cfg, NOW + timedelta(days=cfg.watch.handled_keep_days + 5)) == 0
        assert "Subject of work" in all_text(ws)
    finally:
        store.close()


def test_a_long_backlog_of_aged_mail_goes_a_pass_at_a_time(tmp_path, monkeypatch):
    from engine import set_aside
    from engine.watch import refresh

    monkeypatch.setattr(set_aside, "AGED_AT_ONCE", 2)
    ws, cfg, store = make(tmp_path, [mail(f"bulk{n}", f"a@{LISTS}", bulk=True) for n in range(3)])
    try:
        refresh(ws, store, cfg, "m", NOW)
        late = NOW + timedelta(days=cfg.watch.handled_keep_days + 1)
        assert [set_aside.purge_due(ws, store, cfg, late) for _ in range(3)] == [2, 1, 0]
    finally:
        store.close()
