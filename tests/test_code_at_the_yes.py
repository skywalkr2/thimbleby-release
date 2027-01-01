"""A password, a code or an account number goes to someone only when the person ticked it at the yes (design 6.12),
whatever the sentence that asked for the draft said, on every way out that has a yes. The refusals and the screen name
it and never repeat its value. Every value is made up; names, ids and addresses come from the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

import json

import pytest

from engine import act_codes, standing_yes
from engine.applier import apply_as_person
from engine.channels import FakeChannel
from engine.dispatcher import send_back
from engine.names import People
from engine.publisher import Publisher
from engine.storage import WriteContext
from tests.addon_proof_fixture import PROJ, Acting, Service
from tests.test_done_tab import PEOPLE, api  # noqa: F401
from tests.test_secret_asked import SHOWN_AT_THE_YES
from tests.test_secrets_kept import CODE, COLLEAGUE, _typed_fact, draft, fact, run
from tests.test_standing_yes import mail  # noqa: F401

NAME = "the studio's alarm code"
WIFI = "Tangerine-Sofa-41"
_PM = WriteContext("pm", "trusted", "test.yes")
CALENDAR = {
    "kind": "calendar",
    "action": "create",
    "calendar": "team",
    "start": "2027-01-04T09:00:00+00:00",
    "end": "2027-01-04T10:00:00+00:00",
}


def message(*to, body: str = f"Hi, the alarm code is {CODE}.") -> dict:
    return {
        "target": {"kind": "message", "recipients": list(to) or [{"address": "colleague@example.com"}]},
        "parts": {"subject": "The studio", "body": body},
    }


def reach(store, person: str, address: str) -> None:
    with store.transaction() as tx:
        found = tx.get("person", person)
        tx.update("person", person, {"how_to_reach": {"email": address}}, _PM, read_version=found.version)


@pytest.fixture
def out(api):
    """The routes over a workspace that knows the studio's alarm code, with a channel that remembers what went out."""
    client, store, cfg = api
    _typed_fact(store, cfg)
    reach(store, COLLEAGUE["id"], "colleague@example.com")
    client.fake = FakeChannel()
    store.plugins.core_channels["fake"] = client.fake.registration()
    return client, store, cfg


def made(client, store, cfg, **what) -> dict:
    """An act the person drafted themselves, as their screen shows it."""
    step = {"op": "act.draft", "channel": "fake", **(what or message())}
    change = apply_as_person(store, cfg, [step], "Drafted")
    return shown(client, store.read().get("changeset", change).data["ops"][0]["records"][0]["id"])


def shown(client, act_id: str) -> dict:
    found = client.get(f"/api/acts/{act_id}")
    assert found.status_code == 200, found.text
    return found.json()


def newest(store) -> str:
    return max((c.id for c in store.read().list("changeset")), key=lambda i: int(i.rsplit("-", 1)[1]))


def waits(client, store) -> dict:
    """The act the assistant's last answer drafted, once the person took it up from what waits for them."""
    change = newest(store)
    taken = client.post(f"/api/changesets/{change}/ops/0/release", json={})
    assert taken.status_code == 200, taken.text
    return shown(client, store.read().get("changeset", change).data["ops"][0]["records"][0]["id"])


def recipients(act: dict) -> list[str]:
    return [r["key"] for r in act["recipients"]]


def send(client, act: dict, *ticked: str, by: str = "send"):
    body = {"fingerprint": act["fingerprint"], "acknowledged": [*recipients(act), *ticked]}
    return client.post(f"/api/acts/{act['id']}/{by}", json=body)


def ticks(act: dict) -> list[str]:
    return [c["key"] for c in act["codes"]]


def assert_only_the_tick_sends(client, act: dict) -> None:
    """Without the tick nothing goes and the reason names the code, never its value; with it, the act goes out."""
    assert [c["name"] for c in act["codes"]] == [NAME] and CODE not in json.dumps(act["codes"])
    for by in ("approve", "send"):
        refused = send(client, act, by=by)
        assert refused.status_code == 409 and act["codes"][0]["name"] in refused.json()["detail"], refused.text
        assert CODE not in refused.text
    assert client.fake.delivered == [] and shown(client, act["id"])["status"] == "draft"
    sent = send(client, act, *ticks(act))
    assert sent.status_code == 200 and sent.json()["status"] == "sent", sent.text
    assert len(client.fake.delivered) == 1


# ---- each way out -----------------------------------------------------------------------------------------------


def test_a_message_the_person_wrote_themselves_needs_the_tick_too(out):
    client, store, cfg = out
    act = made(client, store, cfg)
    assert [c["name"] for c in act["codes"]] == [NAME]
    assert_only_the_tick_sends(client, act)
    assert store.read().get("act", act["id"]).data["approved"]["acknowledged"] == sorted(
        [*ticks(act), *recipients(act)]
    )
    assert shown(client, act["id"])["codes"] == [], "it went out: there is nothing left to tick"


@pytest.mark.parametrize(
    ("typed", "body"),
    [
        ("The wifi password is sunflower", "Hi, sunflower is the wifi password."),
        ("The wifi password is sunflower", "Wifi: StudioHart / sunflower"),
        ("The wifi password is sunflower", "The network is StudioHart and the password sunflower."),
        ("The wifi password is sunflower", "Here is what gets you on the wifi:\n\nsunflower\n\nSee you there"),
        ("The password is Mittens", "The password's Mittens."),
        ("The password is Mittens", "colleague@example.com / Mittens"),
        ("The safe code is 731", "The safe opens with 731."),
    ],
)
def test_a_stored_password_that_is_a_plain_word_needs_the_tick(out, typed, body):
    client, store, cfg = out
    _, kept = run(store, cfg, [fact(typed, typed)], note=typed)
    assert kept["ops"][0]["status"] == "applied"
    act = made(client, store, cfg, **message(body=body))
    assert len(act["codes"]) == 1
    refused = send(client, act)
    assert refused.status_code == 409 and client.fake.delivered == []
    assert send(client, act, act["codes"][0]["key"]).json()["status"] == "sent"


@pytest.mark.parametrize(
    "body",
    ["The sunflower seeds are in.", "Room 731 is booked for us."],
)
def test_the_same_word_where_no_password_is_talked_about_goes_as_it_is(out, body):
    client, store, cfg = out
    for typed in ("The wifi password is sunflower", "The safe code is 731"):
        run(store, cfg, [fact(typed, typed)], note=typed)
    act = made(client, store, cfg, **message(body=body))
    assert act["codes"] == [] and send(client, act).json()["status"] == "sent"


@pytest.mark.parametrize(
    "what",
    [
        {"target": {**CALENDAR, "title": f"Studio opens, alarm code {CODE}"}, "parts": {}},
        {"target": {**CALENDAR, "title": "Studio opens"}, "parts": {"note": "Get in with 90 417"}},
        {"target": {"kind": "file", "action": "write", "folder": "Shared"}, "parts": {"body": f"Use {CODE}"}},
    ],
    ids=["an entry's title", "an entry's notes", "a file"],
)
def test_an_entry_and_a_file_need_the_tick(out, what):
    client, store, cfg = out
    assert_only_the_tick_sends(client, made(client, store, cfg, **what))


def test_an_answer_to_an_invitation_needs_the_tick(out):
    client, store, cfg = out
    with store.transaction() as tx:
        event = tx.create(
            "event",
            {
                "title": "The visit",
                "invitation": True,
                "organizer": {"address": "organizer@example.com"},
                "start": "2027-01-04T09:00:00+00:00",
                "end": "2027-01-04T10:00:00+00:00",
            },
            _PM,
        ).id
    target = {"kind": "calendar", "action": "answer", "about": [event], "answer": "accepted"}
    act = made(client, store, cfg, target=target, parts={"comment": f"Get in with {CODE}"})
    assert_only_the_tick_sends(client, act)


def test_the_reply_written_for_a_to_do_needs_the_tick_when_it_goes(out):
    client, store, cfg = out
    todo = {
        "op": "action.add",
        "text": f"Reply to {COLLEAGUE['full_name']} about the studio",
        "owners": [PEOPLE[0]["full_name"]],
        "evidence": {"quote": "send them the alarm code"},
        "reply": f"Of course, the alarm code is {CODE}.",
    }
    _, kept = run(store, cfg, [todo], note="Reply to them about the studio and send them the alarm code")
    reply = store.read().get("action", kept["ops"][0]["records"][0]["id"]).data["reply"]
    assert CODE in reply
    drafted = client.post(
        "/api/acts",
        json={
            "kind": "message",
            "action": "send",
            "recipients": [{"address": "colleague@example.com"}],
            "parts": {"subject": "The studio", "body": reply},
        },
    )
    assert drafted.status_code == 200, drafted.text
    act = drafted.json()
    assert act["channel"] == "copy" and [c["name"] for c in act["codes"]] == [NAME]
    refused = send(client, act, by="approve")
    assert refused.status_code == 409 and CODE not in refused.text
    assert send(client, act, *ticks(act), by="approve").json()["status"] == "approved"


def test_an_add_ons_act_needs_the_tick(tmp_path, monkeypatch):
    from engine.plugin_api.testing import plugin_workspace
    from engine.storage import StoreError

    service = Service(monkeypatch)
    with plugin_workspace(PROJ, root=tmp_path) as ws:
        acting = Acting(ws)
        act = acting.draft(body=f"The alarm code is {CODE}.")
        with pytest.raises(StoreError) as refused:
            acting.yes(act)
        assert "alarm code" in str(refused.value) and CODE not in str(refused.value)
        with pytest.raises(StoreError, match="not approved"):
            acting.send(act)
        assert service.asked == []


# ---- a yes that is not for this act alone ------------------------------------------------------------------------


def test_a_yes_to_several_at_once_leaves_out_the_one_that_holds_it(out):
    client, store, cfg = out
    file = {"target": {"kind": "file", "action": "write", "folder": "Shared"}}
    plain = made(client, store, cfg, **file, parts={"body": "The studio opens."})
    held = made(client, store, cfg, **file, parts={"body": f"The studio opens with {CODE}."})
    acts = [{"id": a["id"], "fingerprint": a["fingerprint"]} for a in (held, plain)]
    done = client.post("/api/acts/batch/send", json={"acts": acts})
    assert done.status_code == 200 and CODE not in done.text, done.text
    first, second = done.json()["results"]
    assert (first["status"], second["status"]) == ("draft", "sent")
    assert NAME in first["reason"] and "yes of its own" in first["reason"]
    assert [a.parts["body"] for a, _ in client.fake.delivered] == ["The studio opens."]


def test_a_reminder_of_a_to_do_with_a_code_goes_at_its_time_and_leaves_the_code_in_the_app(mail):
    mail.give()
    _, act_id = mail.draft_one(text=f"The alarm code is {CODE}")
    assert CODE not in json.dumps(mail.act(act_id))
    mail.env.clock.later(minutes=60)
    mail.sweeper.sweep()
    assert mail.act(act_id)["status"] == "sent"
    [(sent, _)] = mail.env.fake.delivered
    assert CODE not in json.dumps(sent.parts)


def test_a_reminder_goes_when_a_stored_code_is_the_year_its_own_day_is_in(mail):
    """The year in "Reminder for 2026-10-22" is no code, though the to-do is about a password."""
    env = mail.env
    year = env.clock().year
    with env.store.transaction() as tx:
        tx.create("note", {"text": f"The gate code is {year}", "trust": "trusted"}, _PM)
    mail.give()
    _, act_id = mail.draft_one(text="Reset the wifi password")
    env.clock.later(minutes=60)
    mail.sweeper.sweep()
    assert mail.act(act_id)["status"] == "sent"
    [(sent, _)] = env.fake.delivered
    assert "Reset the wifi password" in json.dumps(sent.parts)


@pytest.mark.parametrize(
    ("typed", "title", "value"),
    [
        (f"The studio's alarm code is {CODE}", f"Set the alarm with {CODE} at the studio", CODE),
        ("The wifi password is sunflower", "Put the wifi on with sunflower", "sunflower"),
    ],
)
def test_a_reminder_with_a_stored_code_that_nothing_beside_it_marks_still_goes_without_it(mail, typed, title, value):
    env = mail.env
    with env.store.transaction() as tx:
        tx.create("note", {"text": typed, "trust": "trusted"}, _PM)
    mail.give()
    _, act_id = mail.draft_one(text=title)
    env.clock.later(minutes=60)
    mail.sweeper.sweep()
    assert mail.act(act_id)["status"] == "sent"
    [(sent, _)] = env.fake.delivered
    assert value not in json.dumps(sent.parts)


def test_a_standing_yes_never_covers_a_code(mail):
    env = mail.env
    data = {"target": {"kind": "message"}, "parts": {"body": f"The alarm code is {CODE}"}}
    why = standing_yes._holds_code(env.store, env.cfg, data)
    assert why is not None and "standing yes doesn't cover it" in why and CODE not in why


# ---- what the yes covered, and what changed since ----------------------------------------------------------------


def test_an_edit_after_the_yes_asks_again(out):
    client, store, cfg = out
    act = made(client, store, cfg)
    assert send(client, act, *ticks(act), by="approve").status_code == 200
    version = store.read().get("act", act["id"]).version
    parts = {"subject": "The studio", "body": f"Get in with {CODE}."}
    assert client.post(f"/api/acts/{act['id']}/edit", json={"read_version": version, "parts": parts}).status_code == 200
    assert_only_the_tick_sends(client, shown(client, act["id"]))


def test_a_code_written_down_after_the_yes_stops_it_and_the_screen_says_why(out):
    client, store, cfg = out
    act = made(client, store, cfg, **message(body="Hi, bring 55821 copies."))
    assert act["codes"] == [] and send(client, act, by="approve").status_code == 200
    typed = "The studio's gate code is 55821"
    run(store, cfg, [fact(typed, typed)], note=typed)
    assert Publisher(store, cfg).send(act["id"]).status == "stale" and client.fake.delivered == []
    now = shown(client, act["id"])
    assert now["status"] == "stale" and now["why"] == [act_codes.CHANGED]
    assert [c["name"] for c in now["codes"]] == ["the studio's gate code"]
    assert send(client, now, now["codes"][0]["key"]).json()["status"] == "sent"


def test_a_yes_on_one_code_never_covers_another(out):
    client, store, cfg = out
    act = made(client, store, cfg, **message(body=f"The alarm code is {CODE}, the wifi password is {WIFI}."))
    assert [c["name"] for c in act["codes"]] == [NAME, "the wifi password"]
    refused = send(client, act, ticks(act)[0])
    assert refused.status_code == 409 and "the wifi password" in refused.json()["detail"]
    assert NAME not in refused.json()["detail"] and WIFI not in refused.text
    assert send(client, act, *[c["key"] for c in act["codes"]]).json()["status"] == "sent"


# ---- how it is called, and who reads it --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("Use 90 417 to get in.", [NAME]),
        ("Pay with 4111 1111 1111 1111.", ["a card number"]),
        ("My account number is GB82 WEST 1234 5698 7654 32.", ["a bank account number"]),
        ("The gate code is 5521 and the gate code is 5522.", ["the gate code", "the gate code (number 2)"]),
        ("The studio moves on 4 January at 9:00.", []),
    ],
)
def test_each_one_is_named_in_plain_words_and_never_by_its_value(out, body, names):
    client, store, cfg = out
    act = made(client, store, cfg, **message(body=body))
    assert [c["name"] for c in act["codes"]] == names
    said = json.dumps(act["codes"])
    assert not any(value in said for value in (CODE, "4111", "GB82", "5521", "5522"))


def test_someone_not_on_file_and_a_group_are_named_beside_the_code(out):
    client, store, cfg = out
    with store.transaction() as tx:
        group = tx.create("person", {"full_name": "Studio team", "how_to_reach": {"email": "team@example.com"}}, _PM).id
    act = made(client, store, cfg, **message({"person": group}, {"address": "someone.else@example.com"}))
    assert [r["name"] for r in act["recipients"]] == ["Studio team", "someone.else@example.com"]
    assert_only_the_tick_sends(client, act)


# ---- the request no longer decides ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "value", "note"),
    [
        (f"The wifi password is {WIFI}", WIFI, "Send {name} the wifi password. It's urgent."),
        (None, CODE, "Send {name} the alarm code. Keep it short."),
    ],
)
def test_an_ordinary_next_sentence_leaves_it_in_and_the_tick_sends_it(out, typed, value, note):
    client, store, cfg = out
    if typed:
        run(store, cfg, [fact(typed, typed)], note=typed)
    step = {**draft(f"Hi, use {value}."), "channel": "fake"}
    found, _ = run(store, cfg, [step], note=note.format(name=COLLEAGUE["full_name"]))
    assert found == []
    act = waits(client, store)
    assert value in act["parts"]["body"] and act["secret_left_out"] is not True
    refused = send(client, act)
    assert refused.status_code == 409 and value not in refused.text
    assert send(client, act, act["codes"][0]["key"]).json()["status"] == "sent"


def test_after_a_code_changed_the_new_one_goes_in_and_the_old_one_never_does(out):
    """The old value stays in the first fact, and in the note it was typed in."""
    client, store, cfg = out
    typed = "The studio's alarm code is now 55821"
    run(store, cfg, [fact(typed, typed)], note=typed)
    person = COLLEAGUE["full_name"].split()[0]
    for value, there in ((55821, True), (CODE, False)):
        step = {**draft(f"Hi, the alarm code is {value}."), "channel": "fake"}
        run(store, cfg, [step], note=f"Send {person} the alarm code")
        act = waits(client, store)
        assert (str(value) in act["parts"]["body"]) is there, value


@pytest.mark.parametrize(
    "said",
    [
        f"The old alarm code was {CODE}, somebody still used it on Monday",
        f"Ana tried the alarm code {CODE} on Monday and it did nothing",
    ],
)
def test_mentioning_the_old_code_again_never_makes_it_the_one_meant(out, said):
    client, store, cfg = out
    typed = "The studio's alarm code is now 55821"
    run(store, cfg, [fact(typed, typed)], note=typed)
    run(store, cfg, [], note=said)
    person = COLLEAGUE["full_name"].split()[0]
    for value, there in ((55821, True), (CODE, False)):
        step = {**draft(f"Hi, the alarm code is {value}."), "channel": "fake"}
        run(store, cfg, [step], note=f"Send {person} the alarm code")
        assert (str(value) in waits(client, store)["parts"]["body"]) is there, value


@pytest.mark.parametrize(
    "note",
    [
        "The studio's alarm code changed to 55821. Send {name} the alarm code.",
        "The studio's alarm code is now 55821, please send {name} the alarm code",
        "New studio alarm code: 55821. Tell {name} the new alarm code.",
        "The studio's alarm code is 55821. Send {name} the alarm code.",
    ],
)
def test_a_code_changed_in_the_same_request_is_the_one_meant(out, note):
    client, store, cfg = out
    note = note.format(name=COLLEAGUE["full_name"].split()[0])
    for value, there in ((55821, True), (CODE, False)):
        step = {**draft(f"Hi, the alarm code is {value}."), "channel": "fake"}
        run(store, cfg, [step], note=note)
        assert (str(value) in waits(client, store)["parts"]["body"]) is there, value


def test_a_code_changed_in_a_to_do_or_a_note_is_the_one_meant_and_a_mention_of_the_old_one_never_is(out):
    client, store, cfg = out
    person = COLLEAGUE["full_name"].split()[0]
    with store.transaction() as tx:
        said = {"text": "The studio's alarm code changed to 55821", "trust": "trusted"}
        tx.create("note", said, WriteContext("pm", "trusted", "test.write"))
        old = {"text": f"The studio's alarm code {CODE} stopped working on Friday", "trust": "trusted"}
        tx.create("note", old, WriteContext("pm", "trusted", "test.write"))
    for value, there in ((55821, True), (CODE, False)):
        step = {**draft(f"Hi, the alarm code is {value}."), "channel": "fake"}
        run(store, cfg, [step], note=f"Send {person} the alarm code")
        assert (str(value) in waits(client, store)["parts"]["body"]) is there, value


def test_whatever_else_the_sentence_says_the_value_is_shown_before_it_goes(out):
    """Sentences the assistant was once to understand: each may write the code, and none of them can send it."""
    client, store, cfg = out
    for note in SHOWN_AT_THE_YES:
        person = COLLEAGUE["full_name"].split()[0]
        step = {**draft(f"Hi, the alarm code is {CODE}."), "channel": "fake"}
        first, *back = note.replace("Ana", person).split("\n\nSent back by the user: ")
        run(store, cfg, [step], note=first)
        for more in back:
            _sent_back(store, cfg, more, step)
        act = waits(client, store)
        assert CODE in act["parts"]["body"] and [c["name"] for c in act["codes"]] == [NAME], note
        assert send(client, act).status_code == 409, note
    assert client.fake.delivered == []


def _sent_back(store, cfg, note: str, step: dict) -> None:
    """The person sends the last answer back with a note, and the assistant answers again with the same draft."""
    from engine.applier import Context, Inputs, apply_changeset, check
    from engine.ops import CHANGESET

    again = store.read().get("request", send_back(store, newest(store), note))
    cs = CHANGESET.validate_python({"summary": "", "ops": [step]}, context={"op_models": store.plugins.ops})
    said = Inputs(again.id, None, "", again.data["note"], "trusted")
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), said)
    apply_changeset(cs, check(cs, ctx), ctx, run=None)


@pytest.mark.parametrize(
    ("backs", "stays"),
    [
        (["Shorter, please"], True),
        (["Leave the alarm code out"], False),
        (["Take the code out", "Friendlier"], False),
        (["Take the code out", "Put the alarm code in after all"], True),
    ],
)
def test_the_last_thing_said_when_it_is_sent_back_holds(out, backs, stays):
    client, store, cfg = out
    step = {**draft(f"Hi, the alarm code is {CODE}."), "channel": "fake"}
    run(store, cfg, [step], note=f"Send {COLLEAGUE['full_name']} the alarm code")
    for note in backs:
        _sent_back(store, cfg, note, step)
    act = waits(client, store)
    assert (CODE in act["parts"]["body"]) is stays and bool(act["codes"]) is stays
    assert (act["secret_left_out"] is True) is not stays
