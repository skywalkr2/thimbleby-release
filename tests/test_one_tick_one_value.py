"""A value the person marked as a password or a code leaves only with their tick on that very value (design 6.12): the
tick belongs to the value and not to its name, every text of an act is looked at, and the copied table and the report
to the makers, which have no tick, leave a gap. Every value is made up; names, ids and addresses come from the
fixtures."""

# ruff: noqa: F811

from __future__ import annotations

import json
import re

import pytest

import engine.net
from engine import act_codes, secrets_kept, standing_yes
from engine.applier import apply_as_person
from engine.legacy_names import private_dir
from engine.publisher import Publisher
from engine.storage import WriteContext
from tests.test_act_draft_api import message as mail_message
from tests.test_code_at_the_yes import made, message, out, recipients, send, shown, ticks  # noqa: F401
from tests.test_done_tab import PROJECT, api, make  # noqa: F401
from tests.test_marked_passwords import keep, of, row
from tests.test_report_send import LOCAL_FORM, serve, stop_a_request
from tests.test_secrets_kept import COLLEAGUE

OLD, NEW = "sunflower", "tulipfield"
WIFI = "the wifi password"
WEB = "https" + "://"
_PM = WriteContext("pm", "trusted", "test.yes")


def not_one(client, name: str) -> None:
    done = client.post("/api/passwords/not-one", json=of(row(client, name)))
    assert done.status_code == 200, done.text


def names(act: dict) -> list[str]:
    return [c["name"] for c in act["codes"]]


# ---- a tick belongs to a value


def test_a_tick_on_one_value_never_lets_another_go_under_the_same_name(out):
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body=f"Old: {OLD}. New: {NEW}."))
    assert names(act) == [WIFI]
    assert send(client, act, *ticks(act), by="approve").status_code == 200
    not_one(client, "the wifi password")
    keep(client, "the wifi password", NEW)
    again = client.post(f"/api/acts/{act['id']}/send", json={"fingerprint": act["fingerprint"], "acknowledged": []})
    assert again.status_code != 200 or again.json()["status"] == "stale", again.text
    assert client.fake.delivered == [] and NEW not in again.text
    now = shown(client, act["id"])
    assert now["status"] == "stale" and now["why"] == [act_codes.CHANGED] and names(now) == [WIFI]
    # The tick given before is for the other value, whatever screen still holds it.
    assert send(client, now, *ticks(act)).status_code == 409 and client.fake.delivered == []
    assert send(client, now, *ticks(now)).json()["status"] == "sent"
    # Pressed twice, it goes once.
    assert send(client, now, *ticks(now)).json()["status"] == "sent" and len(client.fake.delivered) == 1


def test_a_draft_reworded_to_another_value_of_the_same_name_asks_again(out):
    client, store, cfg = out
    act = made(client, store, cfg, **message(body="The gate code is 55821."))
    version = store.read().get("act", act["id"]).version
    parts = {"subject": "The studio", "body": "The gate code is 55822."}
    client.post(f"/api/acts/{act['id']}/edit", json={"read_version": version, "parts": parts})
    now = shown(client, act["id"])
    assert names(now) == names(act) and ticks(now) != ticks(act)
    assert send(client, now, *ticks(act)).status_code == 409
    assert send(client, now, *ticks(now)).json()["status"] == "sent"


def test_a_value_that_is_only_called_something_else_since_the_yes_keeps_its_tick(out):
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body=f"Here it is: {OLD}"))
    assert send(client, act, *ticks(act), by="approve").status_code == 200
    keep(client, "the front room", OLD)
    assert shown(client, act["id"])["status"] == "approved"
    assert Publisher(store, cfg).send(act["id"]).status == "sent"


@pytest.mark.parametrize("value", ["731", "4471", OLD])
def test_what_ties_a_tick_to_its_value_never_gives_the_value_away(out, value):
    """Nothing kept or sent holds it, or can be made again by whoever tries every short value there is."""
    from hashlib import blake2b, md5, sha1, sha256, sha512

    client, store, cfg = out
    keep(client, "the front door", value)
    act = made(client, store, cfg, **message(body=f"Here it is: {value}"))
    (key,) = ticks(act)
    tie = key.removeprefix("code:")
    assert send(client, act, key, by="approve").status_code == 200
    assert key in store.read().get("act", act["id"]).data["approved"]["acknowledged"]
    assert re.fullmatch(r"[bcdfghjklmnpqrst]{32,}", tie)
    for plain in (value, f"code:{value}", f"{act['id']}{value}", f"{value}\n"):
        for digest in (md5, sha1, sha256, sha512, blake2b):
            made_again = digest(plain.encode()).hexdigest().translate(act_codes.TIE_LETTERS)
            assert tie not in made_again and made_again[:12] not in tie
    # What it is made with stays on this computer, readable by this user alone, and is in no answer.
    with_key = private_dir(store.path.parent) / act_codes.TICK_KEY
    assert with_key.stat().st_size >= 32
    assert with_key.read_text(encoding="utf-8").strip() not in json.dumps(shown(client, act["id"]))


@pytest.mark.parametrize("left", [None, "", "short\n"])
def test_a_yes_whose_key_is_gone_asks_again_and_never_sends(out, left):
    """As on another computer, or in a workspace made from a backup."""
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body=f"Here it is: {OLD}"))
    assert send(client, act, *ticks(act), by="approve").status_code == 200
    path = private_dir(store.path.parent) / act_codes.TICK_KEY
    path.unlink() if left is None else path.write_text(left, encoding="utf-8")
    assert Publisher(store, cfg).send(act["id"]).status == "stale" and client.fake.delivered == []
    now = shown(client, act["id"])
    assert send(client, now, *ticks(now)).json()["status"] == "sent"


def test_a_key_that_cannot_be_kept_stops_nothing_and_lets_nothing_through(out, monkeypatch):
    client, store, cfg = out

    def refuse(*_a, **_k):
        raise OSError("the disk is full")

    monkeypatch.setattr(act_codes, "write_whole", refuse)
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body=f"Here it is: {OLD}"))
    assert names(act) == [WIFI] and send(client, act).status_code == 409
    assert send(client, act, *ticks(act)).json()["status"] == "sent"


# ---- yeses given before this


@pytest.mark.parametrize("status", ["approved", "uncertain"])
def test_a_yes_saved_with_a_ticked_name_asks_once_more(out, status):
    """An earlier version kept the tick by the value's name, which says nothing of which value it was."""
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body=f"Here it is: {OLD}"))
    assert send(client, act, *ticks(act), by="approve").status_code == 200
    with store.transaction() as tx:
        found = tx.get("act", act["id"])
        yes = {**found.data["approved"], "acknowledged": [*recipients(act), "code:wifi password"]}
        tx.update("act", act["id"], {"approved": yes, "status": status}, _PM, read_version=found.version)
    if status == "approved":
        assert Publisher(store, cfg).send(act["id"]).status == "stale"
    else:
        apply_as_person(store, cfg, [{"op": "act.resend", "id": act["id"]}], "Send it again")
    now = shown(client, act["id"])
    assert now["status"] == "stale" and now["why"] == [act_codes.CHANGED] and client.fake.delivered == []
    assert send(client, now, "code:wifi password").status_code == 409
    assert send(client, now, *ticks(now)).json()["status"] == "sent"


def test_a_yes_saved_before_for_an_act_with_no_value_in_it_still_sends(out):
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, **message(body="See you at nine."))
    assert act["codes"] == [] and send(client, act, by="approve").status_code == 200
    assert Publisher(store, cfg).send(act["id"]).status == "sent"


# ---- every text of an act is looked at

EVENT = {"kind": "calendar", "action": "create", "start": "2027-01-04T09:00:00+00:00", "end": "2027-01-04T10:00:00Z"}


@pytest.mark.parametrize(
    "what",
    [
        {**message(), "account": f"{OLD}@example.com"},
        message({"address": f"{OLD}@example.com"}, body="Hello"),
        message({"address": "colleague@example.com"}, {"address": f"front.{OLD}@example.com", "role": "cc"}, body="Hi"),
        {"target": {"kind": "file", "action": "write", "folder": f"Shared/{OLD}"}, "parts": {"body": "Hello"}},
        {"target": {**EVENT, "calendar": f"Studio {OLD}", "title": "Opens"}, "parts": {}},
        {"target": {**EVENT, "calendar": "team", "title": "Opens", "when": f"at nine, {OLD}"}, "parts": {}},
        {"target": {**EVENT, "calendar": "team", "title": "Opens"}, "parts": {"location": f"Room 5 / {OLD}"}},
        {"target": {**EVENT, "calendar": "team", "title": "Opens"}, "parts": {"source": OLD, "date": "Monday"}},
    ],
    ids=["account", "recipient", "copied to", "folder", "calendar", "when", "place", "a part of any name"],
)
def test_a_value_in_any_text_of_an_act_waits_for_its_tick(out, what):
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    what = json.loads(json.dumps(what).replace("Hi, the alarm code is 90417.", "Hello"))
    act = made(client, store, cfg, **what)
    assert names(act) == [WIFI], act["codes"]
    refused = send(client, act)
    assert refused.status_code == 409 and WIFI in refused.json()["detail"] and client.fake.delivered == []
    assert send(client, act, *ticks(act)).json()["status"] == "sent"


@pytest.mark.parametrize(
    "where",
    [
        {"action": "move", "folder": f"Studio/{OLD}"},
        {"action": "move", "folder": "AAMkAGI2TG93AAA=", "folder_name": f"Studio {OLD}"},
        {"action": "label", "label": OLD.upper()},
        {"action": "label", "label": "Label_7731", "label_name": f"{OLD}, keep"},
    ],
    ids=["folder", "a picked folder's name", "label", "a picked label's name"],
)
def test_filing_mail_under_a_name_that_holds_a_value_waits_for_its_tick(out, where):
    client, store, cfg = out
    client.store = store
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, target={"kind": "mailbox", "about": [mail_message(client)], **where}, parts={})
    assert names(act) == [WIFI]
    several = client.post(
        "/api/acts/batch/send", json={"acts": [{"id": act["id"], "fingerprint": act["fingerprint"]}]}
    ).json()["results"][0]
    assert several["status"] == "draft" and "yes of its own" in several["reason"]
    assert send(client, act).status_code == 409 and client.fake.delivered == []
    assert send(client, act, *ticks(act)).json()["status"] == "sent"


@pytest.mark.parametrize(
    "where",
    [
        {"action": "move", "folder": "AAMkAGI2TG93AAA9QmxhLTk3MzEtNDQ3MQ=="},
        {"action": "label", "label": "Label_7731"},
        {"action": "archive"},
        {"action": "move", "folder": "Sunflowers 2026"},
    ],
)
def test_a_services_own_name_for_a_place_is_no_code(out, where):
    client, store, cfg = out
    client.store = store
    keep(client, "the wifi password", OLD)
    act = made(client, store, cfg, target={"kind": "mailbox", "about": [mail_message(client)], **where}, parts={})
    assert act["codes"] == [] and send(client, act).json()["status"] == "sent"


def test_a_value_that_also_stands_in_the_persons_own_address_asks_only_where_it_is_written(out):
    client, store, cfg = out
    mine = f"anna.{OLD}@example.com"
    cfg.workspace.user.accounts = [mine]
    keep(client, "the wifi password", OLD)
    target = {"kind": "message", "recipients": [{"address": mine.upper()}, {"address": "colleague@example.com"}]}
    act = made(client, store, cfg, account=mine, target=target, parts={"subject": "Lunch", "body": "Hello"})
    assert act["codes"] == [] and send(client, act).json()["status"] == "sent"
    told = made(client, store, cfg, account=mine, target=target, parts={"subject": "Lunch", "body": f"It is {OLD}."})
    assert names(told) == [WIFI] and send(client, told).status_code == 409


def test_the_hour_an_entry_starts_is_no_code(out):
    client, store, cfg = out
    keep(client, "the front door", "0900")
    act = made(client, store, cfg, target={**EVENT, "calendar": "team", "title": "Opens"}, parts={"note": "Come in"})
    assert act["codes"] == []


def test_a_standing_yes_covers_no_value_in_an_account_or_a_folder_either(out):
    client, store, cfg = out
    keep(client, "the wifi password", OLD)
    for data in (
        {"account": f"{OLD}@example.com", "target": {"kind": "message", "recipients": []}, "parts": {"body": "Hello"}},
        {"target": {"kind": "file", "folder": OLD}, "parts": {}},
    ):
        why = standing_yes._holds_code(store, cfg, data)
        assert why is not None and "standing yes doesn't cover it" in why and OLD not in why


# ---- the table copied in place of a follow-up


def _section(client) -> dict:
    return next(s for s in client.get("/api/followups").json() if s["person"] == COLLEAGUE["id"])


def _rename(store, kind: str, record_id: str, name: str, **more) -> None:
    with store.transaction() as tx:
        found = tx.get(kind, record_id)
        tx.update(kind, record_id, {"name": name, **more}, _PM, read_version=found.version)


@pytest.mark.parametrize(
    ("value", "written"),
    [
        (OLD, OLD),
        (OLD, OLD.title()),
        (OLD, "s-u-n-f-l-o-w-e-r"),
        ("731", "731"),
        ("blue river stone", "Blue-river-stone"),
    ],
)
def test_the_copied_table_leaves_a_gap_in_a_projects_name_a_links_label_and_its_address(api, value, written):
    client, store, cfg = api
    keep(client, "the front room", value)
    link = {"label": f"Door {written}", "url": f"{WEB}example.com/{written}/open?c={written}"}
    _rename(store, "project", PROJECT["id"], f"Studio {written}", links=[link])
    make(store, "Lock up", owners=[{"person": COLLEAGUE["id"]}], project=PROJECT["id"])
    with store.transaction() as tx:
        ask = {"to": COLLEAGUE["id"], "title": "Is it open?", "projects": [PROJECT["id"]], "links": [link]}
        tx.create("question", ask, _PM)
    section = _section(client)
    rows = [i["outgoing"] for i in [*section["questions"], *section["actions"]]]
    assert len(rows) == 2 and any(r["links"] for r in rows)
    for r in rows:
        assert r["project_name"] == f"Studio {secrets_kept.GAP}"
        for one in r["links"]:
            assert one == {"label": "Door …", "url": WEB + "example.com/…/open?c=…"}
    # The message holds the same words as the table, and says beside it that something was left out.
    assert written not in section["message"] and section["secret_left_out"] is True


def test_an_address_that_writes_a_value_in_its_own_marks_has_a_gap_too(api):
    client, store, cfg = api
    keep(client, "the front room", "kettle & moss 9")
    door = secrets_kept.door(store, cfg)
    assert door.address(WEB + "example.com/?p=kettle%20%26%20moss%209&x=1") == WEB + "example.com/?p=…&x=1"
    assert door.address(WEB + "example.com/a%20b?x=1") == WEB + "example.com/a%20b?x=1"


def test_the_copied_table_leaves_a_gap_in_the_name_of_the_side_an_item_is_on(api):
    client, store, cfg = api
    keep(client, "the front room", OLD)
    side = client.post("/api/setup/business", json={"name": f"Shop {OLD}", "kind": "business"}).json()["project"]
    make(store, "Lock up", owners=[{"person": COLLEAGUE["id"]}], project=side)
    (row_,) = [a["outgoing"] for a in _section(client)["actions"]]
    assert row_["side_name"] == f"Shop {secrets_kept.GAP}" and OLD not in json.dumps(row_).casefold()


def test_a_projects_name_with_no_value_in_it_stays_whole(api):
    client, store, cfg = api
    keep(client, "the front room", OLD)
    _rename(store, "project", PROJECT["id"], "Sunflowers for Ana")
    make(store, "Lock up", owners=[{"person": COLLEAGUE["id"]}], project=PROJECT["id"])
    section = _section(client)
    assert "Sunflowers for Ana" in section["message"] and not section.get("secret_left_out")


# ---- the report to the makers


@pytest.fixture
def reporting(tmp_path, monkeypatch):
    from tests.test_report_send import make_client

    seen: list = []
    monkeypatch.setattr(engine.net, "TRANSPORT", serve(200, seen))
    client, app, cfg = make_client(tmp_path, LOCAL_FORM)
    with client:
        yield client, app, cfg, seen, private_dir(tmp_path / "ws") / "logs" / "thimbleby.log"


KNOWN = [OLD, "731", "blue river stone"]


def test_the_report_leaves_a_gap_for_every_value_the_app_knows_in_every_part(reporting):
    client, app, cfg, seen, log = reporting
    for n, value in enumerate(KNOWN):
        keep(client, f"the front room {'abc'[n]}", value)
    with app.state.store.transaction() as tx:
        tx.create("fact", {"text": f"The gate password is {NEW}", "basis": "person"}, _PM)
    every = [*KNOWN, NEW]
    said = "It opened " + ", then ".join([*every, "s-u-n-f-l-o-w-e-r", "Blue-River-Stone"]) + " and stopped."
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(f"2026-01-01 ERROR engine.x: opened {v} now\n" for v in every), encoding="utf-8")
    stop_a_request(app, cfg, answer=said)
    facts = client.get("/api/report/facts").json()

    def none_in(text: str) -> bool:
        plain = text.casefold()
        return not any(v in plain for v in (*every, "s-u-n", "blue-river"))

    assert none_in(facts["details"]) and facts["details"].count("opened … now") == len(every)
    assert none_in(facts["answer"]) and "It opened …, then …" in facts["answer"]
    sent = client.post(
        "/api/report/send",
        json={
            "words": said,
            "problems": f"What was happening: {said}",
            "details": f"engine.x: {said}",
            "answer_block": facts["answer"],
            "include_answer": True,
        },
    )
    assert sent.status_code == 200 and sent.json()["ok"] is True, sent.text
    ((_, body),) = seen
    assert none_in(json.dumps(body, ensure_ascii=False)), body
    assert "and stopped." in body["words"] and body["details"].endswith(facts["answer"])
    assert sent.json()["left_out"] is True


@pytest.mark.parametrize("kind", ["comment", "numbers"])
def test_an_idea_and_the_numbers_leave_it_out_of_the_words_too(reporting, kind):
    client, _app, _cfg, seen, _log = reporting
    keep(client, "the front room", OLD)
    body = {"kind": kind, "words": f"Let me type {OLD} once.", "reply_to": f"{OLD}@example.com"}
    assert client.post("/api/report/send", json=body).json()["left_out"] is True
    assert seen[0][1]["words"] == "Let me type … once."
    assert seen[0][1]["reply_to"] == "", "an address with a gap in it reaches nobody"


def test_a_report_with_none_in_it_goes_as_it_was_shown(reporting):
    client, _app, _cfg, seen, _log = reporting
    keep(client, "the front room", OLD)
    words = "The sunflowers I drew on 2026-10-22 are gone."
    sent = client.post("/api/report/send", json={"words": words, "reply_to": "a@example.com"}).json()
    assert sent["left_out"] is False
    assert (seen[0][1]["words"], seen[0][1]["reply_to"]) == (words, "a@example.com")


@pytest.mark.parametrize("kind", ["problem", "comment", "numbers"])
def test_a_copied_report_is_the_text_that_would_be_sent(reporting, kind):
    client, _app, _cfg, seen, _log = reporting
    keep(client, "the front room", OLD)
    body = {
        "kind": kind,
        "words": f"It opened with {OLD} and stopped.",
        "reply_to": "a@example.com",
        "problems": f"What was happening: typing {OLD}",
        "details": f"engine.x: opened {OLD} now",
    }
    copied = client.post("/api/report/copy", json=body)
    assert copied.status_code == 200 and copied.json()["left_out"] is True, copied.text
    assert seen == [], "a copy sends nothing"
    sent = client.post("/api/report/send", json=body).json()
    ((_, out),) = seen
    assert OLD not in json.dumps([copied.json(), out])
    parts = {"words", "reply_to", "version", "system", "problems", "details"}
    assert {k: copied.json()[k] for k in parts} == {"details": "", **{k: out[k] for k in parts if k in out}}
    assert (sent["removed_lines"], sent["left_out"]) == (copied.json()["removed_lines"], True)


def test_a_copy_may_be_longer_than_the_form_takes_and_an_empty_one_is_refused(reporting):
    client, *_ = reporting
    long = {"kind": "comment", "words": "word " * 2000}
    assert client.post("/api/report/send", json=long).status_code == 422
    assert client.post("/api/report/copy", json=long).json()["words"] == long["words"].strip()
    assert client.post("/api/report/copy", json={"words": ""}).status_code == 422
