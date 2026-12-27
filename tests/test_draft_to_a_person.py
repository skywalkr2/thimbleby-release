"""A message the person asks for from somebody's page (design 7.13): their words go in as their own note, the draft is a
message to that person that waits for their yes, and the change leads to it. Names come from the fixtures."""

from __future__ import annotations

import json

import pytest

from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in
from tests import test_reply_found as found
from tests import test_sides as shared
from tests.test_sides import BUSINESS_ID, NOW, WEEK_PERSON

base, env, client = shared.base, shared.env, found.client  # the app on the same workspace
SUBJECT, BODY = "The harbor proofs", "Hi, the harbor proofs are a day late.\n\nThey go out tomorrow."


@pytest.mark.parametrize("status", ["draft", "withdrawn"])
def test_a_message_asked_for_in_the_persons_words_is_drafted_and_its_change_leads_to_it(env, client, status):
    ws, cfg, store = env
    name = WEEK_PERSON["name"]
    op = {
        "op": "act.draft",
        "channel": "copy",
        "target": {"kind": "message", "action": "send", "recipients": [{"person": name}]},
        "parts": {"subject": SUBJECT, "body": BODY},
    }
    set_responder(lambda task: json.dumps({"ops": [op]}))
    note = f"Draft a message to {name}: the harbor proofs are a day late"
    asked = hand_in(ws, store, note=note, project=BUSINESS_ID, now=NOW, cfg=cfg).request
    process(ws, store, cfg, Router(cfg, store, env={}), asked, now=NOW)

    change = client.get(f"/api/changes/{asked}").json()["changeset"]
    assert [(op["op"], op["status"]) for op in change["ops"]] == [("act.draft", "held")] and change["made"] == []
    client.post(f"/api/changesets/{change['id']}/ops/0/release", json={}).raise_for_status()  # "Read the draft"

    (made,) = client.get(f"/api/changes/{asked}").json()["changeset"]["made"]
    assert (made["kind"], made["label"], made["record"]["kind"]) == ("message", SUBJECT, "act")
    (act,) = client.get("/api/acts", params={"status": ["draft"]}).json()["acts"]
    assert (act["id"], act["channel"], act["parts"]["body"]) == (made["id"], "copy", BODY)
    if status == "withdrawn":  # taken back, there is nothing left to open
        client.post(f"/api/acts/{act['id']}/withdraw", json={"read_version": act["version"]}).raise_for_status()
        assert client.get(f"/api/changes/{asked}").json()["changeset"]["made"] == []
