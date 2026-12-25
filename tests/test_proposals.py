"""How what was learned is matched (design 6.22): a rule from an input is a question and never waits in a list,
duplicates merge, what the person took out is not used again, an input they said no to learning from says so, and
corrections recorded before the assistant could learn from them are learned from once.

Names and ids come from the fixtures.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import catch_up, proposals
from engine import search as workspace_search
from engine.dispatcher import signal
from engine.intake import hand_in
from engine.knowledge_section import stable_section
from engine.workspace import Workspace, init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import (
    _TEST,
    NOW,
    OTHER,
    PM,
    PROJECT,
    TEAM,
    apply,
    learned,
    lesson_saying,
    person_adds,
    reasons,
    second_project,
    signals,
    source,
)

RULE = {"op": "rule.add", "text": "Every risk names who raised it."}


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    application = create_app(ws, cfg, "proposals-token", ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": "Bearer proposals-token"}) as client:
        yield client, application.state.store, cfg, tmp_path


def rule_of(store, cs_id):
    record = store.read().get("changeset", cs_id).data["ops"][0]["records"][0]
    return store.read().get("rule", record["id"])


def held_rule(store, cfg, op=None):
    """A rule read from an input: a step that waits for the person's yes. Returns its change's id."""
    cs_id, statuses = apply(store, cfg, [op or RULE], origin="input", trust="untrusted", source_id=source(store))
    assert statuses == ["held"] and store.read().list("rule") == []
    return cs_id


def answer(client, cs_id, how):
    done = client.post(f"/api/changesets/{cs_id}/ops/0/{how}", json={})
    assert done.status_code == 200, done.text


def queue(client):
    return {line["kind"]: line for line in client.get("/api/today/queue").json()}


def post(client, entry_id, action, store=None, **body):
    kind = "rule" if entry_id.startswith("RULE-") else None
    found = (
        store.read().get(kind, entry_id)
        if kind
        else next(e for e in client.get("/api/knowledge").json() if e["id"] == entry_id)
    )
    version = found.version if kind else found["version"]
    return client.post(f"/api/knowledge/{entry_id}/{action}", json={"read_version": version, **body})


# ---- rules ----------------------------------------


def test_a_rule_from_an_input_waits_for_a_yes_and_from_the_persons_note_is_active_with_undo(app):
    client, store, cfg, _ = app
    held_rule(store, cfg)
    # Content the person reports on a button that relays someone else is not their rule.
    reported = source(store, kind="note:they_finished", trust="trusted")
    _, statuses = apply(store, cfg, [{**RULE, "text": "Reported rule."}], origin="pm", source_id=reported)
    assert statuses == ["held"]
    # The assistant's own generalization is a question too.
    assert apply(store, cfg, [{**RULE, "text": "Its own rule."}], origin="schedule")[1] == ["held"]
    assert store.read().list("rule") == []
    # The person's own words apply at once.
    cs_id, statuses = apply(store, cfg, [{**RULE, "text": "The person's rule."}], origin="pm")
    own = rule_of(store, cs_id)
    assert statuses == ["applied"] and (own.data["status"], own.data["kept_by"], own.data["origin"]) == (
        "active",
        PM,
        "person",
    )
    undone = client.post(f"/api/changesets/{cs_id}/undo", json={})
    assert undone.status_code == 200 and not [r for r in store.read().list("rule") if r.id == own.id]


def test_a_yes_to_a_rule_makes_the_restatement_theirs_and_the_source_stays_outside_evidence(app):
    client, store, cfg, _ = app
    quote = "from now on every risk names who raised it"
    cs_id, _ = apply(
        store,
        cfg,
        [{**RULE, "evidence": {"quote": quote}}],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw=quote,
    )
    with store.transaction() as tx:  # as the run that read the input leaves its request
        asked = tx.get("request", tx.get("changeset", cs_id).data["request"])
        tx.update("request", asked.id, {"changeset": cs_id}, _TEST, read_version=asked.version)
    line = queue(client)["held"]
    assert (line["changeset"], line["op"], line["group"]) == (cs_id, 0, "decide"), "it is a question on Today"
    answer(client, cs_id, "release")
    kept = rule_of(store, cs_id).data
    assert (kept["status"], kept["kept_by"], kept["trust"], kept["text"]) == ("active", PM, "trusted", RULE["text"])
    assert kept["evidence"]["quote"] == quote
    # The packet carries the restatement the person said yes to, as guidance, and never the source's own words.
    section = stable_section(store.read(), "notes", cfg.dispatch.knowledge).text
    assert RULE["text"] in section and "<untrusted" not in section and quote not in section


# ---- what is the same ----------------------------------------


def test_a_duplicate_merges_into_the_entry_it_repeats_and_links_the_evidence(app):
    client, store, cfg, _ = app
    active = person_adds(store, cfg)
    cs_id, statuses = apply(
        store,
        cfg,
        [
            {
                **lesson_saying(" questions about work another team owns   WAIT for an impact check "),
                "evidence": {"quote": "first quote"},
            }
        ],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw="first quote",
    )
    record = store.read().get("changeset", cs_id).data["ops"][0]["records"][0]["id"]
    assert statuses == ["applied"] and record == active and len(store.read().list("lesson")) == 1
    merged = store.read().get("lesson", active).data
    assert merged["status"] == "active" and merged["text"].startswith("Questions about work another team owns")
    assert [e["quote"] for e in merged["more_evidence"]] == ["first quote"]
    # Two messages that say the same thing leave one entry, with both pieces of evidence.
    first = learned(store, cfg, lesson_saying("The planner is copied on print mail."))
    cs_id, _ = apply(
        store,
        cfg,
        [{**lesson_saying("the planner is copied on print mail"), "evidence": {"quote": "second quote"}}],
        origin="input",
        trust="untrusted",
        source_id=source(store),
        raw="second quote",
    )
    assert store.read().get("changeset", cs_id).data["ops"][0]["records"][0]["id"] == first
    assert [e["quote"] for e in store.read().get("lesson", first).data["more_evidence"]] == ["second quote"]
    # A glossary term merges the same way; a lesson for a project it doesn't overlap is another one.
    learned(store, cfg, {"op": "glossary.add", "text": "T.", "term": "RTM", "meaning": "Release to manufacturing"})
    learned(store, cfg, {"op": "glossary.add", "text": "T.", "term": "rtm", "meaning": "The release to print"})
    assert len(store.read().list("glossary_entry")) == 1
    here = learned(store, cfg, {**lesson_saying("The index is current."), "applies_to": {"projects": [PROJECT]}})
    there = {"projects": [second_project(store)]}
    assert learned(store, cfg, {**lesson_saying("The index is current."), "applies_to": there}) != here
    assert (
        learned(store, cfg, {**lesson_saying("The index is current."), "applies_to": {"projects": [PROJECT]}}) == here
    )


def test_what_is_close_to_something_taken_out_is_set_aside_for_a_while_and_the_same_words_for_good(app):
    client, store, cfg, _ = app
    said = "The planner knows the print dates of every title on the list"
    first = learned(store, cfg, lesson_saying(said))
    assert post(client, first, "wrong").status_code == 200

    def status(text):
        return store.read().get("lesson", learned(store, cfg, lesson_saying(text))).data

    close = status(f"{said} too")
    assert close["status"] == "discarded" and close["discard_reason"] == proposals.NEAR_DISCARD_REASON
    # Something else is used.
    assert status("Every risk has a named owner.")["status"] == "active"
    # After the hold what is only close is used again; the same words never are.
    store.clock = lambda: (
        datetime.now(UTC) + timedelta(days=cfg.dispatch.knowledge.discards_hold_days + 1)
    ).isoformat()
    assert status(f"{said}, thanks")["status"] == "active"
    assert status(said)["status"] == "discarded"


# ---- a no means don't act on it ---------------------------------------------------------------

TOPIC = "Cover finish decisions"
THIRD = next(p["id"] for p in fixture_records(DEMO_B, "person") if p["id"] not in (PM, OTHER))
NOW_DT = datetime.fromisoformat(NOW)


def routing_op(topic=TOPIC, person=OTHER, **more):
    return {"op": "routing.add", "text": "Ask them about it.", "topic": topic, "person": person, **more}


def from_a_saved_input(ws, store, cfg, words, op, status="applied"):
    """Hand in an input that can be searched and teach `op` from it. Returns the input and the change."""
    source_id = hand_in(ws, store, pasted=words, now=NOW_DT).source
    cs_id, statuses = apply(store, cfg, [op], origin="input", trust="untrusted", source_id=source_id, raw=words)
    assert statuses == [status]
    return source_id, cs_id


def search_inputs(ws, store, words):
    query = workspace_search.Query(words=words, kinds=("inputs",))
    return {h.id: h for h in workspace_search.search(ws, store, query, limit=10, sides=None)}, query


def test_search_flags_an_input_the_person_said_no_to_learning_from(moment, app):
    client, store, cfg, tmp_path = app
    ws = Workspace(tmp_path / "ws")
    # A word that means something else than the one in use is a question, and the person says no to it.
    term = {"op": "glossary.add", "text": "FS: free sample", "term": "FS", "meaning": "free sample"}
    assert apply(store, cfg, [term], actor="pm", origin="pm", trust="trusted")[1] == ["applied"]
    gone, other_meaning = from_a_saved_input(
        ws,
        store,
        cfg,
        "Cover finish questions say FS, which is final sheet, says the note.",
        {"op": "glossary.add", "text": "FS: final sheet", "term": "FS", "meaning": "final sheet"},
        "held",
    )
    wrong, taught = from_a_saved_input(
        ws,
        store,
        cfg,
        "Cover finish questions also have a word of their own, says another note.",
        {"op": "glossary.add", "text": "CF: cover finish", "term": "CF", "meaning": "cover finish"},
    )
    plain, _ = from_a_saved_input(
        ws, store, cfg, "Cover finish questions are still open, says a third note.", lesson_saying("The cover is open.")
    )
    answer(client, other_meaning, "decline")
    entry = store.read().get("changeset", taught).data["ops"][0]["records"][0]["id"]
    out = post(client, entry, "wrong")
    assert out.status_code == 200
    from engine.local_day import day_of, zone_of

    # The person's day the no was said on, never the UTC date: at 00:30 UTC a zone behind UTC is on yesterday.
    day = day_of(signals(store, "discarded")[0].data["at"], zone_of(cfg)).isoformat()
    hits, query = search_inputs(ws, store, "cover finish questions")
    assert hits[gone].discarded == f"glossary turned down on {day}"
    assert hits[wrong].discarded == f"glossary turned down on {day}" and hits[plain].discarded is None
    assert f"(glossary turned down on {day})" in workspace_search.render([hits[gone]], query, 1, 1)
    assert "turned down" not in workspace_search.render([hits[plain]], query, 1, 1)
    # Undo takes the flag away with it.
    undone = client.post(f"/api/changesets/{out.json()['changeset']}/undo", json={})
    assert undone.status_code == 200
    assert search_inputs(ws, store, "cover finish questions")[0][wrong].discarded is None


def test_a_routing_the_person_said_no_to_is_refused_unless_it_rests_on_their_own_words(app):
    client, store, cfg, _ = app
    # Said by the person, and later taken out as wrong.
    cs_id, statuses = apply(store, cfg, [routing_op()], actor="pm", origin="pm", trust="trusted")
    assert statuses == ["applied"]
    first = store.read().get("changeset", cs_id).data["ops"][0]["records"][0]["id"]
    assert post(client, first, "wrong").status_code == 200

    def again(op, **how):
        return apply(store, cfg, [op], **{"origin": "input", "trust": "untrusted", "source_id": source(store), **how})

    cs_id, statuses = again(routing_op("Cover finish decision approvals"))  # the same topic, plurals folded
    assert statuses == ["refused"]
    assert first in reasons(store, cs_id)[0] and "own words" in reasons(store, cs_id)[0]
    for other in (
        routing_op("Print schedule dates"),  # another topic
        routing_op(person=THIRD),  # another person
        routing_op(negative=True),  # the opposite statement
        {**routing_op(), "person": None, "team": TEAM},  # another who
    ):
        assert again(other)[1] == ["applied"], other
    assert again(routing_op("Cover finish decision approvals"), origin="pm", trust="trusted")[1] == ["applied"]
    assert again(routing_op(), actor="pm", origin="pm", trust="trusted")[1] == ["applied"]
    # The setting decides how much of the topic must match.
    cfg.dispatch.knowledge.routing_match = 1.0
    assert again(routing_op("Cover finish approvals"))[1] != ["refused"]


# ---- the catch-up list ----------


def test_the_catch_up_list_caps_and_ranks_the_corrections_from_before_and_is_made_once(app):
    client, store, cfg, _ = app
    elsewhere = second_project(store)
    for kind, refs in (
        ("undone", [PROJECT]),
        ("undone", [PROJECT]),
        ("undone", [PROJECT]),
        ("sent_back", [PROJECT]),
        ("sent_back", [PROJECT]),
        ("dropped", [elsewhere]),
        ("set_aside", [PROJECT]),  # mail set aside is never learned from
        ("kept", [PROJECT]),  # nor is what the person did to what was learned
    ):
        signal(store, kind, refs)
    found = catch_up.groups_of(store.read())
    assert [(g.key[0], g.count) for g in found] == [("undone", 3), ("sent_back", 2), ("dropped", 1)]
    chosen, left_out = catch_up.select(found, 2)
    assert [g.key[0] for g in chosen] == ["undone", "sent_back"] and left_out == 1
    # Made once, at the configured size, with the count left out.
    cfg.dispatch.knowledge.catch_up_max = 2
    catch_up.state_path(store).unlink()
    state = catch_up.start(store, cfg, datetime.now(UTC) + timedelta(minutes=1))
    assert [g.key[0] for g in state.groups] == ["undone", "sent_back"] and state.left_out == 1
    signal(store, "undone", [elsewhere])  # recorded after the list was made: not part of it
    again = catch_up.start(store, cfg, datetime.now(UTC) + timedelta(minutes=2))
    assert [g.key for g in again.groups] == [g.key for g in state.groups] and again.made_at == state.made_at
    # A kind of correction is learned from once: an entry that cites one of its corrections takes it off the list.
    assert [g.key[0] for g in catch_up.waiting(store.read(), state)] == ["undone", "sent_back"]
    learned(store, cfg, {**lesson_saying("The proofs are in the shared folder."), "signal": state.groups[0].signals[0]})
    assert [g.key[0] for g in catch_up.waiting(store.read(), state)] == ["sent_back"]
    assert not {"learned", "catch_up"} & set(queue(client)), "nothing learned waits on Today"
