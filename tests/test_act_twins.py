"""One message waits once (design 6.12; S-3213): pressing Review before sending again opens the message that waits,
other words change it and take its yes away, and once one is sent no twin of it is left waiting. Every address is on
example.com."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from engine.applier import apply_as_person
from engine.publisher import Publisher
from tests.test_act_draft_api import ACCOUNT, BODY, client, draft, message, to_person  # noqa: F401
from tests.test_publisher import api  # noqa: F401
from tests.test_reply_sent import ASKS, Owes

OTHER = {**BODY, "body": "The proofs ship on Tuesday."}


@pytest.fixture
def owes(client):  # noqa: F811
    return Owes(client)


def ask(owes, action: str = "reply", parts=BODY, mail=None, **more):
    made = draft(owes.api, to_person(owes.api, action=action), parts=parts, in_reply_to=mail or owes.mail, **more)
    assert made.status_code == 200, made.text
    return made.json()


def waiting(owes) -> list[str]:
    asked = "&".join(f"status={s}" for s in ("draft", "approved", "sending", "stale", "failed", "uncertain"))
    return [a["id"] for a in owes.api.get(f"/api/acts?{asked}").json()["acts"]]


def approve(owes, act: str) -> None:
    shown = owes.api.get(f"/api/acts/{act}").json()
    yes = {"fingerprint": shown["fingerprint"], "acknowledged": [r["key"] for r in shown["recipients"]]}
    assert owes.api.post(f"/api/acts/{act}/approve", json=yes).status_code == 200


@pytest.mark.parametrize("action", ["reply", "reply_all", "forward"])
def test_a_second_press_opens_the_message_that_waits(owes, action):
    first = ask(owes, action)
    assert first["waits"] is None
    again = ask(owes, action)
    assert (again["id"], again["waits"], again["changeset"]) == (first["id"], "same", None)
    assert again["version"] == first["version"] and waiting(owes) == [first["id"]]


def test_two_windows_that_press_at_once_give_one_draft(owes):
    with ThreadPoolExecutor(4) as pool:
        made = list(pool.map(lambda _: ask(owes)["id"], range(4)))
    assert len(set(made)) == 1 and waiting(owes) == [made[0]]


def test_other_words_change_the_one_that_waits_and_take_its_yes_away(owes):
    first = ask(owes)
    approve(owes, first["id"])
    changed = ask(owes, parts=OTHER)
    assert (changed["id"], changed["waits"], changed["status"]) == (first["id"], "changed", "draft")
    assert changed["parts"] == OTHER and changed["approved_at"] is None
    assert waiting(owes) == [first["id"]]
    # Undo puts the words back; the yes covered them, but it is asked for again all the same.
    assert owes.api.post(f"/api/changesets/{changed['changeset']}/undo", json={"ops": None}).status_code == 200
    assert owes.api.get(f"/api/acts/{first['id']}").json()["parts"] == BODY


def test_the_same_words_leave_the_yes_as_it_was(owes):
    first = ask(owes)
    approve(owes, first["id"])
    assert ask(owes)["status"] == "approved"


def test_what_the_person_changed_where_it_waits_is_never_written_over_by_the_first_words(owes):
    first = ask(owes)
    mine = {**BODY, "body": "The proofs ship on Monday, in two boxes."}
    edited = owes.api.post(f"/api/acts/{first['id']}/edit", json={"read_version": first["version"], "parts": mine})
    assert edited.status_code == 200
    again = ask(owes)
    assert (again["id"], again["waits"], again["parts"]) == (first["id"], "same", mine)


def test_going_back_to_earlier_words_is_a_change_too(owes):
    first = ask(owes)
    ask(owes, parts=OTHER)
    back = ask(owes)
    assert (back["id"], back["waits"], back["parts"]) == (first["id"], "changed", BODY)


def test_another_message_other_people_or_another_kind_of_answer_is_drafted(owes):
    first = ask(owes)["id"]
    other_mail = message(owes.api, key="other", text=ASKS)
    ids = [
        first,
        ask(owes, mail=other_mail)["id"],
        ask(owes, "reply_all")["id"],
        draft(
            owes.api,
            {"kind": "message", "action": "reply", "recipients": [{"address": "wren@example.com", "kind": "email"}]},
            parts=BODY,
            in_reply_to=owes.mail,
        ).json()["id"],
    ]
    assert len(set(ids)) == 4


def test_a_new_message_in_other_words_is_another_message(owes):
    """Nothing ties a new message to the one waiting but its words, so nothing the person wrote is written over."""

    def new(parts):
        return draft(owes.api, to_person(owes.api, action="send"), parts=parts, account="mailbox:work-mail").json()

    first = new(BODY)
    assert (new(BODY)["id"], new(BODY)["waits"]) == (first["id"], "same")
    assert new(OTHER)["id"] != first["id"]


def test_one_that_was_taken_back_or_sent_no_longer_waits(owes):
    first = ask(owes)["id"]
    assert owes.api.post(f"/api/acts/{first}/withdraw").status_code == 200
    second = ask(owes)
    assert second["id"] != first and second["waits"] is None
    assert owes.says_yes(second["id"]) == "sent"
    assert ask(owes)["id"] not in (first, second["id"])


def test_one_nobody_can_say_went_out_is_opened_and_never_changed(owes):
    owes.service(mode="timeout_after_send", answer="unknown")
    act = ask(owes)["id"]
    owes.says_yes(act)
    Publisher(owes.api.store, owes.api.cfg).resume()
    again = ask(owes)
    assert (again["id"], again["status"], again["waits"]) == (act, "uncertain", "same")
    assert ask(owes, parts=OTHER)["id"] != act


@pytest.mark.parametrize("by_hand", [False, True])
def test_sending_one_takes_a_twin_that_was_left_waiting_with_it(owes, by_hand):
    """Two that waited before one message waited only once: sending either takes the other away, and leaves the one in
    other words."""
    app, words = owes.api, {"action": "reply", "recipients": [{"person": owes.api.person, "kind": "email"}]}
    ops = [
        {
            "op": "act.draft",
            "channel": "copy" if by_hand else "fake",
            "target": {"kind": "message", **words},
            "parts": parts,
            "in_reply_to": owes.mail,
            **({} if by_hand else {"account": "mailbox:work-mail"}),
        }
        for parts in (BODY, BODY, OTHER)
    ]
    for op in ops:
        apply_as_person(app.store, app.cfg, [op], "Drafted an act")
    newest, twin, first = waiting(owes)
    approve(owes, twin)
    if by_hand:
        approve(owes, first)
        assert app.post(f"/api/acts/{first}/settle", json={"answer": "sent"}).status_code == 200
    else:
        assert owes.says_yes(first) == "sent"
    assert waiting(owes) == [newest]
    assert app.get(f"/api/acts/{twin}").json()["status"] == "withdrawn"


def test_a_message_that_did_not_go_out_leaves_its_twin(owes):
    op = {
        "op": "act.draft",
        "channel": "fake",
        "account": "mailbox:work-mail",
        "target": {
            "kind": "message",
            "action": "reply",
            "recipients": [{"person": owes.api.person, "kind": "email"}],
        },
        "parts": BODY,
        "in_reply_to": owes.mail,
    }
    for _ in range(2):
        apply_as_person(owes.api.store, owes.api.cfg, [op], "Drafted an act")
    twin, first = waiting(owes)
    owes.service(mode="fail")
    assert owes.says_yes(first) == "failed"
    assert waiting(owes) == [twin, first]


MINE = {**BODY, "body": "The proofs ship on Monday, in two boxes."}


def in_my_words(owes, act) -> None:
    edit = {"read_version": act["version"], "parts": MINE}
    assert owes.api.post(f"/api/acts/{act['id']}/edit", json=edit).status_code == 200


def test_other_words_never_replace_the_persons_own_until_they_say_so(owes):
    """S-3269"""
    first = ask(owes)
    in_my_words(owes, first)
    approve(owes, first["id"])
    kept = ask(owes, parts=OTHER)
    assert (kept["id"], kept["waits"], kept["parts"], kept["status"]) == (first["id"], "yours", MINE, "approved")
    assert kept["changeset"] is None and waiting(owes) == [first["id"]]
    replaced = ask(owes, parts=OTHER, over=True)
    assert (replaced["id"], replaced["waits"], replaced["parts"]) == (first["id"], "changed", OTHER)
    assert owes.api.post(f"/api/changesets/{replaced['changeset']}/undo", json={"ops": None}).status_code == 200
    assert owes.api.get(f"/api/acts/{first['id']}").json()["parts"] == MINE
    again = ask(owes, parts=OTHER)  # once taken back, they are asked about as before (S-3278)
    assert (again["waits"], again["parts"]) == ("yours", MINE)


def test_pressing_again_follows_what_the_account_allows_now(owes):
    """S-3269: one drafted while acting was off can be sent once it is on again, and the other way round."""
    allowed = owes.api.cfg.watch.acting
    allowed.remove(ACCOUNT)
    first = ask(owes)
    assert first["copied_because"] == "acting_off"
    assert ask(owes)["waits"] == "same"
    allowed.append(ACCOUNT)
    again = ask(owes)
    assert (again["id"], again["waits"], again["copied_because"]) == (first["id"], "changed", None)
    assert again["acting"] is True and again["parts"] == BODY and ask(owes)["waits"] == "same"
    allowed.remove(ACCOUNT)
    off = ask(owes)
    assert (off["id"], off["waits"], off["copied_because"]) == (first["id"], "changed", "acting_off")
    assert waiting(owes) == [first["id"]]


def test_what_was_left_out_is_no_longer_said_once_the_words_are_others(owes):
    """S-3269"""
    first = ask(owes, secret_left_out=True)
    assert first["secret_left_out"] is True
    assert ask(owes, parts=OTHER)["secret_left_out"] is None
