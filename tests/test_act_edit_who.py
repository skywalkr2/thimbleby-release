"""Changing who a draft goes to and which account sends it, on its card (design 6.12, 7.4): the person's own change to
an act that hasn't gone. Every change takes the yes back, so what goes out is always what the last yes covered. Built
on the act tests' workspace; every address is on example.com."""

from __future__ import annotations

import pytest

from engine import acts
from engine.applier import apply_as_person
from engine.channels import FakeChannel
from engine.config.schema import WatchSource
from tests.test_act_actions import ACCOUNT, BODY, MAILBOX, OTHER_ACCOUNT, draft_target, env, saved_message  # noqa: F401
from tests.test_publisher import api  # noqa: F401  (the API fixture)

NEW = "someone.new@example.com"


@pytest.fixture
def mail(api):  # noqa: F811
    """The API with two connected mailboxes, acting on for the first, and a channel that carries both."""
    for name, label in ((MAILBOX, "Work mail"), ("home-mail", "Home mail")):
        api.cfg.watch.sources.append(WatchSource(id=name, connector="mailbox", label=label))
    api.cfg.watch.acting.append(ACCOUNT)
    api.fake = FakeChannel(accounts=("mailbox",))
    api.store.plugins.core_channels["fake"] = api.fake.registration()
    return api


def drafted(client, *, channel="fake", account=ACCOUNT, recipients=None) -> dict:
    op = {
        "op": "act.draft",
        "channel": channel,
        "target": {"kind": "message", "recipients": recipients or [{"person": client.person, "kind": "email"}]},
        "parts": BODY,
        **({"account": account} if account else {}),
    }
    cs = apply_as_person(client.store, client.cfg, [op], "Drafted an act")
    act_id = client.store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]
    return client.get(f"/api/acts/{act_id}").json()


def approve(client, act: dict) -> dict:
    yes = {"fingerprint": act["fingerprint"], "acknowledged": [r["key"] for r in act["recipients"] if r["reasons"]]}
    answer = client.post(f"/api/acts/{act['id']}/approve", json=yes)
    assert answer.status_code == 200, answer.text
    return client.get(f"/api/acts/{act['id']}").json()


def edit(client, act: dict, **change):
    return client.post(f"/api/acts/{act['id']}/edit", json={"read_version": act["version"], **change})


def test_editing_a_drafts_recipients_through_the_api_changes_them_and_clears_the_yes(mail):
    act = approve(mail, drafted(mail))
    assert act["status"] == "approved"
    kept = {"person": mail.person, "address": act["recipients"][0]["address"], "role": "cc"}

    now = edit(mail, act, recipients=[{"address": NEW, "role": "to"}, kept]).json()

    assert [(r["address"], r["role"]) for r in now["recipients"]] == [(NEW, "to"), (kept["address"], "cc")]
    assert now["status"] == "draft" and now["approved_by"] is None and now["fingerprint"] != act["fingerprint"]
    assert now["parts"] == act["parts"] and now["account"] == ACCOUNT  # nothing else moved
    # Somebody the app doesn't know is called out, and the yes that was given before covers nothing now.
    assert "new" in now["recipients"][0]["reasons"]
    old = {"fingerprint": act["fingerprint"], "acknowledged": [r["key"] for r in now["recipients"]]}
    assert mail.post(f"/api/acts/{act['id']}/send", json=old).status_code == 409
    assert mail.fake.calls == []
    unticked = {"fingerprint": now["fingerprint"], "acknowledged": []}
    assert mail.post(f"/api/acts/{act['id']}/send", json=unticked).status_code == 409
    assert mail.fake.calls == []


def test_an_edit_from_an_older_look_is_refused_and_changes_nothing(mail):
    act = drafted(mail)
    assert edit(mail, act, recipients=[{"address": NEW}]).status_code == 200
    late = edit(mail, act, recipients=[{"address": "someone.else@example.com"}])
    assert late.status_code == 409
    assert [r["address"] for r in mail.get(f"/api/acts/{act['id']}").json()["recipients"]] == [NEW]


@pytest.mark.parametrize(
    "recipients",
    [
        [],
        [{"address": NEW, "role": "cc"}],
        [{"address": NEW}, {"address": NEW.upper(), "role": "cc"}],
        [{"address": "not an address"}],
        [{"address": f"{NEW}, other@example.com"}],
        [{"address": f"{NEW}\nBcc: other@example.com"}],
    ],
    ids=["nobody", "only copied", "twice", "no address", "two in one", "a header in it"],
)
def test_recipients_that_cant_be_sent_to_are_refused_and_the_yes_stays(mail, recipients):
    act = approve(mail, drafted(mail))
    assert edit(mail, act, recipients=recipients).status_code in (409, 422)
    now = mail.get(f"/api/acts/{act['id']}").json()
    assert now["status"] == "approved" and now["fingerprint"] == act["fingerprint"]


def test_an_edit_with_nothing_to_change_is_refused(mail):
    assert edit(mail, drafted(mail)).status_code == 422


def test_a_copy_message_draft_offers_send_from_for_an_account_with_acting_on_and_the_edit_refingerprints_the_act(mail):
    act = approve(mail, drafted(mail, channel="copy", account=None))
    assert act["channel"] == "copy" and act["account"] is None
    offered = mail.get(f"/api/acts/{act['id']}/accounts").json()["accounts"]
    assert [a["id"] for a in offered] == [ACCOUNT]  # the other one has acting off

    now = edit(mail, act, account=ACCOUNT).json()

    assert now["channel"] == "fake" and now["account"] == ACCOUNT and now["copied_because"] is None
    assert now["status"] == "draft" and now["fingerprint"] != act["fingerprint"]
    assert now["parts"] == act["parts"] and now["recipients"][0]["address"] == act["recipients"][0]["address"]
    stale = mail.post(f"/api/acts/{act['id']}/send", json={"fingerprint": act["fingerprint"], "acknowledged": []})
    assert stale.status_code == 409 and mail.fake.calls == []
    sent = mail.post(
        f"/api/acts/{act['id']}/send",
        json={"fingerprint": now["fingerprint"], "acknowledged": [r["key"] for r in now["recipients"]]},
    ).json()
    assert sent["status"] == "sent" and len(mail.fake.calls) == 1


def test_an_account_whose_switch_is_off_keeps_the_draft_with_copy_and_says_why(mail):
    now = edit(mail, drafted(mail, channel="copy", account=None), account=OTHER_ACCOUNT).json()
    assert now["channel"] == "copy" and now["copied_because"] == "acting_off" and now["account"] == OTHER_ACCOUNT


def test_every_account_send_from_offers_is_taken_whichever_channel_carries_it(mail):
    """Two kinds of account, each with a channel of its own: a draft moves between them and goes by the new one's."""
    other = FakeChannel(accounts=("other-kind",))
    mail.store.plugins.core_channels["other"] = other.registration()
    signed_in = "other-kind:someone@example.com"
    mail.cfg.watch.acting.append(signed_in)
    act = approve(mail, drafted(mail))

    there = edit(mail, act, account=signed_in).json()
    assert (there["channel"], there["account"], there["status"]) == ("other", signed_in, "draft")
    back = edit(mail, there, account=ACCOUNT).json()
    assert (back["channel"], back["account"], back["status"]) == ("fake", ACCOUNT, "draft")
    assert mail.fake.calls == [] and other.calls == []


@pytest.mark.parametrize("change", ["recipients", "account", "parts"])
def test_undoing_an_edit_once_the_message_went_is_refused_and_the_record_says_what_went(mail, change):
    mail.cfg.watch.acting.append(OTHER_ACCOUNT)
    act = drafted(mail)
    to = {
        "recipients": [{"address": NEW, "role": "to"}],
        "account": OTHER_ACCOUNT,
        "parts": {**act["parts"], "body": "The words that went"},
    }
    edited = edit(mail, act, **{change: to[change]}).json()
    made = next(c.id for c in mail.store.read().list("changeset") if _is_edit(c))
    yes = {"fingerprint": edited["fingerprint"], "acknowledged": [r["key"] for r in edited["recipients"]]}
    assert mail.post(f"/api/acts/{act['id']}/send", json=yes).json()["status"] == "sent"
    sent = mail.get(f"/api/acts/{act['id']}").json()
    assert len(mail.fake.calls) == 1

    answer = mail.post(f"/api/changesets/{made}/undo", json={"ops": None})

    now = mail.get(f"/api/acts/{act['id']}").json()
    assert (now["recipients"], now["account"], now["parts"]) == (sent["recipients"], sent["account"], sent["parts"])
    assert now["status"] == "sent" and (answer.status_code == 409 or not answer.json().get("restored")), answer.text


def test_undoing_an_edit_before_the_message_goes_still_works(mail):
    act = drafted(mail)
    edit(mail, act, recipients=[{"address": NEW, "role": "to"}])
    made = next(c.id for c in mail.store.read().list("changeset") if _is_edit(c))
    assert mail.post(f"/api/changesets/{made}/undo", json={"ops": None}).status_code == 200
    now = mail.get(f"/api/acts/{act['id']}").json()
    assert now["recipients"] == act["recipients"]


def _is_edit(changeset) -> bool:
    return any((o.get("op") or {}).get("op") == "act.edit" or o.get("op") == "act.edit" for o in changeset.data["ops"])


def test_an_account_nothing_sends_through_is_refused(mail):
    act = drafted(mail, channel="copy", account=None)
    assert edit(mail, act, account="other-kind:someone@example.com").status_code == 409
    assert mail.get(f"/api/acts/{act['id']}").json()["version"] == act["version"]


def test_the_accounts_offered_for_a_reply_are_ones_that_can_answer_it(env):  # noqa: F811
    """A reply through a signed-in service goes only through the account its message came in on, since the service finds
    the message there; a plain mailbox writes the reply itself, so any of them can carry it."""
    env.cfg.watch.acting.append(OTHER_ACCOUNT)
    asked = saved_message(env, "thread")
    reply = draft_target(
        env,
        {"kind": "message", "action": "reply", "recipients": [{"person": env.ana, "kind": "email"}]},
        parts=BODY,
        in_reply_to=asked,
    )
    offered = [a.id for a in acts.accounts_for(env.store, env.cfg, env.act(reply))]
    assert offered == [OTHER_ACCOUNT, ACCOUNT]  # by name: Home mail, Work mail
    archive = draft_target(env, {"kind": "mailbox", "action": "archive", "about": [asked]})
    assert acts.accounts_for(env.store, env.cfg, env.act(archive)) == []


def test_changing_the_recipients_keeps_what_was_known_about_the_ones_that_stay(env):  # noqa: F811
    """An address the assistant took from outside text stays called out for that when the person only adds someone, and
    a person keeps the address the draft was to."""
    reach = {"email": ["first.one@example.com", "first.two@example.com"]}
    with env.store.transaction() as tx:
        from tests.test_publisher import _TEST

        found = tx.get("person", env.ana)
        tx.update("person", env.ana, {"how_to_reach": reach}, _TEST, read_version=found.version)
    act_id = draft_target(
        env, {"kind": "message", "recipients": [{"person": env.ana, "kind": "email"}]}, parts=BODY, account=ACCOUNT
    )
    with env.store.transaction() as tx:
        found = tx.get("act", act_id)
        target = found.data["target"]
        outside = {"person": None, "address": NEW, "kind": None, "role": "to", "from_text": True, "called_out": True}
        second = {**target["recipients"][0], "address": "first.two@example.com"}
        changed = {"target": {**target, "recipients": [second, outside]}}
        tx.update("act", act_id, changed, _TEST, read_version=found.version)
    version = env.store.read().get("act", act_id).version
    who = [{"person": env.ana, "role": "cc"}, {"address": NEW}, {"person": env.ben}]
    env.person_op("act.edit", act_id, read_version=version, recipients=who)

    ana, outside, ben = env.act(act_id)["target"]["recipients"]
    assert (ana["address"], ana["role"]) == ("first.two@example.com", "cc")
    assert outside["from_text"] is True and outside["called_out"] is True
    assert ben["person"] == env.ben and ben["from_text"] is False
