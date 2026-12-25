"""Two entries, or a sender and an entry, that are likely one person are asked about and never joined on a guess
(S-1775, design 6.11): one question for each two, all of them at once; yes makes one entry, no is kept and never asked
again; and adding someone who is on file says so."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import get_args

import pytest

from engine import contact_tally, likely_same, person_look, whose_shown
from engine.applier import undo
from engine.people_forget import forget_person
from engine.storage import StoreError, WriteContext
from engine.today_queue import queue
from tests import test_person_look as looks
from tests.test_people_suggestions import fake_reads_mail  # noqa: F401
from tests.test_person_look import NOW

env = looks.env

PM = WriteContext(actor="pm", trust="trusted", op="test.make")


def person(env, full_name: str, *emails: str, **more) -> str:
    reach = {"how_to_reach": {"email": list(emails)}} if emails else {}
    with env[2].transaction() as tx:
        return tx.create("person", {"full_name": full_name, **reach, **more}, PM).id


def held(env, person_id: str) -> dict:
    return env[2].read().get("person", person_id, include_deleted=True).data


def lines(env, now=NOW) -> list:
    return [x for x in queue(env[0], env[2], env[1], now) if x.kind == "same_person"]


def pairs(env) -> list[tuple[str, str | None, str]]:
    return [(q.person, q.other, q.why) for q in likely_same.asks(env[2], env[1])]


def test_two_entries_with_one_name_one_address_or_an_address_that_holds_the_name_are_asked_about_once(env):
    full = person(env, "Wren Aldous", "wren@quarryfold.example.com")
    again = person(env, "wren  aldous", "w1@home.example.com")
    shares = person(env, "The Aldous Office", "wren@quarryfold.example.com")
    fits = person(env, "Reception Desk", "ode.marlin@quarryfold.example.com")
    named = person(env, "Ode Marlin")
    # The entry offered as the one that stays has a full name, then more ways to reach them, then is the older.
    assert pairs(env) == [(full, shares, "address"), (full, again, "name"), (fits, named, "fits")]
    said = {(x.state, x.subject, x.other) for x in lines(env)}
    assert ("address", "Wren Aldous", "The Aldous Office") in said


def test_today_shows_a_line_for_each_reason_two_look_alike(env):
    """Through the route the screen reads: a reason it doesn't know would leave the whole of Today unread."""
    person(env, "Wren Aldous", "wren@quarryfold.example.com")
    person(env, "wren aldous", "w1@home.example.com")
    person(env, "Reception Desk", "ode.marlin@quarryfold.example.com")
    person(env, "Ode Marlin")
    person(env, "Tamsin Orrell", "tamsin@quarryfold.example.com")
    person(env, "The Orrell Yard", "tamsin@quarryfold.example.com")
    read = env[3].get("/api/today/queue")
    assert read.status_code == 200, read.text
    shown = [x for x in read.json() if x["kind"] == "same_person"]
    assert {x["state"] for x in shown} == set(get_args(likely_same.Why))
    assert all(x["subject"] and x["other"] and x["text"] for x in shown)


def test_what_two_people_may_well_share_is_no_question(env):
    """A first name, a shared mailbox, a surname, somebody forgotten, and the person's own entry."""
    _, cfg, store, _ = env
    person(env, "Wren Aldous", "office@quarryfold.example.com")
    person(env, "Wren", "wren@home.example.com")
    person(env, "Ode Aldous", "office@quarryfold.example.com")
    person(env, "Ila Marlin", "office@quarryfold.example.com")
    person(env, store.read().get("person", cfg.workspace.user.person).data["full_name"])
    gone = person(env, "Ila Marlin")
    forget_person(env[0], store, cfg, gone, read_version=1, summary="Forgot someone")
    assert pairs(env) == []


def test_yes_makes_one_entry_with_undo_and_the_person_may_keep_the_other(env):
    ws, cfg, store, client = env
    first, second = person(env, "Wren Aldous", "a@one.example.com"), person(env, "Wren Aldous", "b@two.example.com")
    (asked,) = client.get("/api/same-person").json()["questions"]
    assert (asked["person"], asked["other"], asked["why"]) == (first, second, "name")
    done = client.post("/api/same-person/answer", json={"key": asked["key"], "same": True, "keep": second}).json()
    assert done["person"] == second and held(env, second)["how_to_reach"]["email"] == [
        "b@two.example.com",
        "a@one.example.com",
    ]
    assert store.read().get("person", first) is None and lines(env) == []
    # Pressed a second time, on a page that has not caught up: said, and nothing changes.
    again = client.post("/api/same-person/answer", json={"key": asked["key"], "same": True})
    assert again.status_code == 409
    assert client.post(f"/api/changesets/{done['changeset']}/undo", json={}).json()["left"] == []
    assert store.read().get("person", first) is not None and len(lines(env)) == 1


def test_no_is_kept_for_that_pair_for_good_and_a_third_entry_is_still_asked_about(env):
    _, cfg, store, client = env
    first, second = person(env, "Wren Aldous"), person(env, "Wren Aldous")
    (asked,) = client.get("/api/same-person").json()["questions"]
    done = client.post("/api/same-person/answer", json={"key": asked["key"], "same": False}).json()
    assert pairs(env) == [] and lines(env, NOW + timedelta(days=400)) == []
    third = person(env, "Wren Aldous")
    assert {frozenset((p, o)) for p, o, _ in pairs(env)} == {frozenset((first, third)), frozenset((second, third))}
    undo(store, done["changeset"])
    assert len(pairs(env)) == 3, "Undo of the no asks again"


def test_every_pair_is_asked_about_at_once_and_not_now_puts_one_off(env):
    client = env[3]
    for n in range(5):
        person(env, f"Wren Aldous{'abcde'[n]}")
        person(env, f"Wren Aldous{'abcde'[n]}")

    def asked() -> list[str]:
        return [x["key"] for x in client.get("/api/today/queue").json() if x["kind"] == "same_person"]

    first, *rest = asked()
    assert len(rest) == 4
    assert client.post("/api/suggestions/not-now", json={"key": first}).status_code == 200
    assert asked() == rest


def test_the_look_asks_about_a_name_on_file_instead_of_leaving_them_out(env):
    ws, cfg, store, client = env
    known = person(env, "Correspondent A", "old@example.com")
    before = len(store.read().list("person"))
    looks.look(env)
    (offer,) = [o for o in store.read().list("person_offer") if o.data.get("may_be")]
    assert (offer.data["address"], offer.data["may_be"], offer.data["status"]) == ("c0@example.com", known, "offered")
    (ask,) = likely_same.asks(store, cfg)
    assert (ask.person, ask.name, ask.address, ask.offer) == (known, "Correspondent A", "c0@example.com", offer.id)
    assert person_look.waiting_offers(store) == [], "never offered as someone new as well"
    (line,) = [x for x in client.get("/api/today/queue").json() if x["kind"] == "same_person"]
    assert (line["person"], line["sender_address"]) == (known, "c0@example.com")
    # Yes: the address goes on the entry there is, in one change.
    done = client.post("/api/same-person/answer", json={"key": ask.key, "same": True}).json()
    assert done["person"] == known and held(env, known)["how_to_reach"]["email"] == [
        "old@example.com",
        "c0@example.com",
    ]
    assert likely_same.asks(store, cfg) == []
    undo(store, done["changeset"])
    assert held(env, known)["how_to_reach"]["email"] == ["old@example.com"] and len(likely_same.asks(store, cfg)) == 1
    # No: they are someone else, added as such, and the two are never asked about.
    done = client.post("/api/same-person/answer", json={"key": ask.key, "same": False}).json()
    assert done["person"] != known and held(env, done["person"])["how_to_reach"]["email"] == ["c0@example.com"]
    assert likely_same.asks(store, cfg) == [] and len(store.read().list("person")) >= before + 1


def test_the_rule_alone_notices_a_sender_with_the_full_name_of_someone_on_file(env, monkeypatch):
    """With no answer from the assistant at all, the look's own rule keeps the question."""
    _, cfg, store, _ = env
    tally = contact_tally.tally
    as_shown = {"c1@example.com": "Wren Aldous", "c0@example.com": "Ode Marlin"}
    monkeypatch.setattr(
        contact_tally,
        "tally",
        lambda store, cfg: [
            dataclasses.replace(c, shown=name, name=name) if (name := as_shown.get(c.address)) else c
            for c in tally(store, cfg)
        ],
    )
    person(env, "Wren Aldous", "old@example.com")
    assert person_look.note_likely(store, cfg) == 1 and person_look.note_likely(store, cfg) == 0, "each address once"
    (ask,) = likely_same.asks(store, cfg)
    assert (ask.name, ask.address, ask.why) == ("Wren Aldous", "c1@example.com", "name")


# ---- adding someone by hand ------------------------------------------------------------------------------------------


def test_adding_someone_on_file_says_so_and_someone_else_with_the_name_is_added_and_never_asked_about(env):
    _, cfg, store, client = env
    first = person(env, "Wren Aldous", "a@one.example.com", aliases=["Wren Quarry"])
    for body in (
        {"full_name": "wren aldous"},
        {"full_name": "Wren Quarry"},
        {"full_name": "Ode Marlin", "how_to_reach": {"email": ["A@one.example.com"]}},
    ):
        said = client.post("/api/people", json=body)
        assert said.status_code == 409 and said.headers["X-Cockpit-Needs"] == "on-file"
        assert "Wren Aldous" in said.json()["detail"]
    made = client.post("/api/people", json={"full_name": "Wren Aldous", "distinct": True}).json()["id"]
    assert held(env, made)["not_same_as"] == [first] and pairs(env) == []
    # An address may be shared too, once the person said so, and it is kept for both.
    shared = {"full_name": "Wren Aldous", "distinct": True, "how_to_reach": {"email": ["a@one.example.com"]}}
    third = client.post("/api/people", json=shared).json()["id"]
    assert held(env, third)["how_to_reach"]["email"] == ["a@one.example.com"]
    assert sorted(held(env, third)["not_same_as"]) == sorted([first, made]) and pairs(env) == []


@pytest.mark.parametrize(
    ("one", "other", "said"),
    [
        (("Wren Aldous", "w@a.example.com"), ("wren  aldous", "W@a.example.com"), "same"),
        (("Wren Aldous",), ("Wren Aldous", "w@a.example.com"), "same"),
        (("Wren Aldous", "555 0100"), ("Wren Aldous", "w@a.example.com"), "same"),
        (("Wren Aldous", "w@a.example.com"), ("Wren Aldous", "w@b.example.com"), "unsure"),
        (("Wren Aldous", "555 0100"), ("Wren Aldous", "555 0199"), "unsure"),
        (("Wren Aldous", "555 0100"), ("Ode Aldous", "555 0100"), "unsure"),
        (("Wren Aldous", "home@a.example.com"), ("Ode Aldous", "home@a.example.com"), "different"),
        (("Wren Aldous", "w@a.example.com"), ("Ode Aldous", "o@a.example.com"), "different"),
    ],
)
def test_one_rule_says_same_different_or_unsure_from_a_name_and_the_ways_to_reach_them(one, other, said):
    (name, *ways), (theirs, *their_ways) = one, other
    shared = {"home@a.example.com"}
    assert likely_same.compare([name], ways, [theirs], their_ways, shared) == said
    assert likely_same.compare([theirs], their_ways, [name], ways, shared) == said


def test_two_people_with_one_number_are_asked_about_once_and_both_keep_it(env):
    """A couple with one home number, saved from the form: the second was refused whatever the person said."""
    client = env[3]
    number = {"how_to_reach": {"phone": ["555 0100"]}}
    first = client.post("/api/people", json={"full_name": "Wren Aldous", **number}).json()["id"]
    asked = client.post("/api/people", json={"full_name": "Ode Aldous", **number})
    assert asked.status_code == 409 and asked.headers["X-Cockpit-Needs"] == "on-file"
    second = client.post("/api/people", json={"full_name": "Ode Aldous", "distinct": True, **number}).json()["id"]
    assert held(env, second)["how_to_reach"]["phone"] == ["555 0100"]
    assert held(env, second)["not_same_as"] == [first]
    assert pairs(env) == [], "the answer is kept: Today never asks about the two"
    # It is known to be shared now, so a third person in the house is simply added.
    third = client.post("/api/people", json={"full_name": "Ila Aldous", **number})
    assert third.status_code == 200 and pairs(env) == []
    # Changing one of them asks nothing again.
    told = client.post(f"/api/people/{second}", json={"how_to_reach": {"phone": ["555 0100", "555 0199"]}})
    assert told.status_code == 200


def test_a_number_added_on_a_page_that_someone_has_is_asked_about_and_kept_with_the_answer(env):
    client, store = env[3], env[2]
    first = person(env, "Wren Aldous", "home@quarryfold.example.com")
    other = person(env, "Ode Marlin")
    add = {"reach_add": {"email": ["home@quarryfold.example.com"]}}
    asked = client.post(f"/api/people/{other}", json=add)
    assert asked.status_code == 409 and asked.headers["X-Cockpit-Needs"] == "on-file"
    assert not held(env, other).get("how_to_reach")
    done = client.post(f"/api/people/{other}", json={**add, "distinct": True}).json()
    assert held(env, other)["how_to_reach"]["email"] == ["home@quarryfold.example.com"]
    assert held(env, other)["not_same_as"] == [first] and pairs(env) == []
    undo(store, done["changeset"])
    assert not held(env, other).get("how_to_reach") and not held(env, other).get("not_same_as")


def test_a_pasted_line_with_someones_address_and_another_name_is_asked_about_not_skipped(env):
    client = env[3]
    first = person(env, "Wren Aldous", "home@quarryfold.example.com")
    text = "Ode Aldous <home@quarryfold.example.com>\nWren Aldous <home@quarryfold.example.com>"
    rows = client.post("/api/setup/people-paste/preview", json={"text": text}).json()["people"]
    assert [(r["kind"], [m["id"] for m in r["matches"]]) for r in rows] == [("ask", [first]), ("on_file", [])]
    done = client.post("/api/setup/people-paste", json={"text": text, "answers": {"0": "someone_else"}}).json()
    assert done["added"] == ["Ode Aldous"]
    (made,) = [p for p in env[2].read().list("person") if p.data["full_name"] == "Ode Aldous"]
    assert made.data["how_to_reach"]["email"] == ["home@quarryfold.example.com"]
    assert made.data["not_same_as"] == [first]


def test_thats_them_puts_what_was_typed_on_their_entry_and_never_writes_over_it(env):
    _, cfg, store, client = env
    first = person(env, "Wren Aldous", "a@one.example.com", relation="my cousin")
    typed = {"full_name": "Wren Aldous", "relation": "a friend", "how_to_reach": {"email": ["b@two.example.com"]}}
    done = client.post(f"/api/people/{first}/add-details", json=typed).json()
    assert held(env, first)["how_to_reach"]["email"] == ["a@one.example.com", "b@two.example.com"]
    assert held(env, first)["relation"] == "my cousin"
    assert client.post(f"/api/people/{first}/add-details", json=typed).json() == {"changeset": None}
    undo(store, done["changeset"])
    assert held(env, first)["how_to_reach"]["email"] == ["a@one.example.com"]


def test_a_pasted_line_with_a_name_on_file_is_asked_about_and_same_puts_its_address_on_them(env):
    _, cfg, store, client = env
    first = person(env, "Wren Aldous", "a@one.example.com")
    text = "Wren Aldous <b@two.example.com>"
    (row,) = client.post("/api/setup/people-paste/preview", json={"text": text}).json()["people"]
    assert row["kind"] == "ask" and [m["id"] for m in row["matches"]] == [first]
    assert client.post("/api/setup/people-paste", json={"text": text}).json()["asked"] == ["Wren Aldous"]
    client.post("/api/setup/people-paste", json={"text": text, "answers": {"0": "same"}})
    assert held(env, first)["how_to_reach"]["email"] == ["a@one.example.com", "b@two.example.com"]


# ---- joining from a person's page ------------------------------------------------------------------------------------


def test_the_preview_says_what_moves_and_the_join_refuses_when_an_entry_changed_since(env):
    _, cfg, store, client = env
    first, second = person(env, "Wren Aldous", "a@one.example.com"), person(env, "W. Aldous", "b@two.example.com")
    with store.transaction() as tx:
        for n in range(2):
            tx.create("action", {"text": f"Send form {n}", "owners": [{"person": second}]}, PM)
    seen = client.get("/api/same-person/preview", params={"person": first, "other": second}).json()
    assert seen["moves"] == [{"kind": "action", "count": 2}] and seen["reach"] == ["b@two.example.com"]
    assert seen["names"] == ["W. Aldous"] and seen["problem"] is None
    body = {k: seen[k] for k in ("person", "other", "read_version", "other_read_version")}
    assert client.post("/api/same-person/join", json={**body, "other_read_version": 7}).status_code == 409
    assert store.read().get("person", second) is not None
    done = client.post("/api/same-person/join", json=body).json()
    named = store.read().get("person", first).data["full_name"]
    assert (done["person"], done["person_name"]) == (first, named), "the screen opens the entry that stands, by name"
    assert {
        o["person"] for a in store.read().list("action") for o in a.data["owners"] if "Send form" in a.data["text"]
    } == {first}
    assert client.post(f"/api/changesets/{done['changeset']}/undo", json={}).json()["rules_left"] is False
    you = cfg.workspace.user.person
    refused = client.get("/api/same-person/preview", params={"person": first, "other": you}).json()
    assert (
        refused["problem"]
        and client.post(
            "/api/same-person/join", json={"person": first, "other": you, "read_version": 1, "other_read_version": 1}
        ).status_code
        == 409
    )


def test_a_question_that_was_answered_is_said_to_be(env):
    with pytest.raises(StoreError, match="answered"):
        likely_same.find(env[2], env[1], "PER-1:PER-2")
    assert whose_shown.standing(env[2], env[1]) == []
