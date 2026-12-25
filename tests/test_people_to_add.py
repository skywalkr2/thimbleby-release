"""The one list of people to add (S-1288, design 6.22, 7.7): a correspondent is offered in one place, once, whether the
weekly look offered them or messages named them; a sender named in many messages is one row; a business is never offered
as a person; and answering the row settles every copy. The person's path: a new source's intake holds an add for each
message that names someone, and Today's list of people found in the mail is the other place they are offered. Names and
addresses are generated; the AI is the stub."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import people_to_add, review_batches
from engine.applier import decline_held, release
from tests.conftest import without_first_go  # noqa: F401
from tests.test_people_suggestions import fake_reads_mail, message, who  # noqa: F401
from tests.test_source_intake import NOW, lines_of, make, read, requests_of
from tests.test_source_intake import with_changeset as _with_changeset

pytestmark = pytest.mark.usefixtures("first_window_held")

HOLD = "A new person named only in outside content: add them?"


def named(name):
    return {"op": "person.add", "full_name": name, "role": "writes from the agency"}


def hold_adds(store, request_id, ops, extra_status="held"):
    """A changeset the applier made for a message: each op held for the person's yes, as an add of someone from outside
    content is."""
    cs_id = _with_changeset(store, request_id, [(o["op"], extra_status) for o in ops])
    found = store.read().get("changeset", cs_id)
    outcomes = [
        {**o, "op": ops[i], "reason": HOLD, "label": f"Would add {ops[i]['full_name']}"}
        for i, o in enumerate(found.data["ops"])
    ]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": outcomes}, review_batches._PM, read_version=found.version)
    return cs_id


def finish(store, requests):
    for r in requests:
        with store.transaction() as tx:
            cur = tx.get("request", r.id)
            tx.update("request", r.id, {"state": "done"}, review_batches._PM, read_version=cur.version)


@pytest.fixture
def env(tmp_path):
    """A mailbox with a correspondent who wrote seven times and one who wrote once, read as a new source's intake."""
    items = [message(f"a{i}", who(0)) for i in range(7)] + [message("b0", who(1))]
    ws, cfg, store = make(tmp_path, items)
    read((ws, cfg, store))
    yield ws, cfg, store
    store.close()


def rows(env):
    ws, cfg, store = env
    return people_to_add.rows(store, cfg)


def test_a_correspondent_the_mail_names_is_one_row_in_the_one_list_and_not_a_row_of_the_review(env):
    """The owner's picture: the same correspondent was a review row ("Would add a person") and, with 7 messages between
    them, a person Today offers. It is one row, in the list of people, with its count and its address, and the review
    of the source holds no row for it."""
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named(who(0).split(" <")[0])])
    finish(store, rest)
    (row,) = rows(env)
    assert (row.name, row.count, row.address) == ("Correspondent A", 7, "c0@example.com")
    assert [h.index for h in row.holds] == [0]
    (people,) = lines_of(env, "people_offers")
    assert people.count == 1
    assert lines_of(env, "held") == []
    for line in lines_of(env, "intake_review", "review"):
        assert [i for i in line.items if i.kind == "held"] == [], "the person is not a row of the review"
        assert "held" not in (line.outcome or {})


def test_a_correspondent_offered_by_the_weekly_look_and_named_by_a_message_is_one_row_with_both(env):
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named("Correspondent A")])
    finish(store, rest)
    with store.transaction() as tx:
        offer = tx.create(
            "person_offer",
            {
                "name": "Correspondent A",
                "address": "c0@example.com",
                "why": "Writes to you often.",
                "relation": "your agent",
                "from_them": 7,
                "to_them": 0,
                "status": "offered",
                "offered_at": NOW.isoformat(),
            },
            review_batches._PM,
        )
    (row,) = rows(env)
    assert (row.id, row.offer, row.relation, len(row.holds)) == (offer.id, offer.id, "your agent", 1)
    assert row.messages == ["Subject of a0"]
    (line,) = lines_of(env, "people_offers")
    assert line.count == 1, "one person is one thing to pick, however it was offered"


def test_a_sender_named_in_seven_messages_is_one_row_with_every_quote_and_one_answer_settles_every_copy(env):
    """The house-search agent was offered seven times, once for each message. One row, the words of each message kept
    once, and answering it releases one add and settles the other six: none is left waiting."""
    ws, cfg, store = env
    requests = requests_of(store, intake="m")
    mine = requests[:7]
    changes = [hold_adds(store, r.id, [named("Correspondent A")]) for r in mine]
    finish(store, requests[7:])
    (row,) = rows(env)
    assert len(row.holds) == 7
    assert row.messages == [f"Subject of a{n}" for n in range(7)]
    release(store, cfg, row.holds[0].changeset, row.holds[0].index)
    settled = people_to_add.settled_with(store, cfg, row.holds[0].changeset, row.holds[0].index)
    assert settled == 6
    assert rows(env) == []
    states = [store.read().get("changeset", c).data["ops"][0]["status"] for c in changes]
    assert states.count("applied") == 1 and states.count("undone") == 6
    assert len([p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]) == 1


def test_a_name_that_is_a_business_on_file_is_never_offered_as_a_person(env):
    """S-1245's rule on this list: a shop the assistant itself recorded as an organization is a business, so its row
    is flagged and its answer is that it is a business, never the add of a person."""
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named("Correspondent B")])
    finish(store, rest)
    with store.transaction() as tx:
        tx.create("organization", {"name": "Correspondent B"}, review_batches._PM)
    (row,) = rows(env)
    assert row.business is True


def test_a_name_already_on_file_as_a_person_is_not_a_business(env):
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named("Correspondent B")])
    finish(store, rest)
    (row,) = rows(env)
    assert row.business is False


def test_the_sender_beside_the_group_offer_that_holds_their_mail_names_the_group(env):
    """A sender is offered once, beside the group offer that holds their mail: the row says which group, when two of the
    group's items came from a message the sender wrote."""
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named("Correspondent A")])
    finish(store, rest)
    personal = cfg.workspace.project.personal
    source = store.read().get("request", first.id).data["source"]
    with store.transaction() as tx:
        made = [
            tx.create(
                "action",
                {
                    "text": text,
                    "status": "open",
                    "owners": [{"person": cfg.workspace.user.person}],
                    "project": personal,
                    "evidence": {"source": source, "quote": text},
                },
                review_batches._PM,
            ).id
            for text in ("View the house on Elm Street", "Book the second viewing")
        ]
        tx.create(
            "area_offer",
            {
                "name": "House search",
                "why": "Listings and viewings.",
                "items": [{"kind": "action", "id": i} for i in made],
                "status": "offered",
                "offered_at": NOW.isoformat(),
            },
            review_batches._PM,
        )
    (row,) = rows(env)
    assert row.group == "House search"


def test_a_sender_with_no_group_offer_has_no_group(env):
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    hold_adds(store, first.id, [named("Correspondent A")])
    finish(store, rest)
    (row,) = rows(env)
    assert row.group is None


def test_a_held_add_that_waits_on_a_question_or_a_side_is_not_in_the_list(env):
    ws, cfg, store = env
    first, *rest = requests_of(store, intake="m")
    cs_id = hold_adds(store, first.id, [named("Correspondent A")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "question": "QST-9"}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    assert rows(env) == []


def test_not_this_one_declines_every_copy_and_nobody_is_added(env):
    ws, cfg, store = env
    requests = requests_of(store, intake="m")
    for r in requests[:3]:
        hold_adds(store, r.id, [named("Correspondent A")])
    finish(store, requests[3:])
    (row,) = rows(env)
    assert len(row.holds) == 3
    decline_held(store, row.holds[0].changeset, row.holds[0].index)
    people_to_add.settled_with(store, cfg, row.holds[0].changeset, row.holds[0].index)
    assert rows(env) == []
    assert not [p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]


def with_a_to_do_for_them(store, cs_id):
    """The same message also proposed a to-do owned by the person it would add (`$new:0`), held until that add is in."""
    found = store.read().get("changeset", cs_id)
    outcomes = [
        *found.data["ops"],
        {
            "index": len(found.data["ops"]),
            "op": {
                "op": "action.add",
                "text": "Send the signed form back",
                "owners": ["$new:0"],
                "evidence": {"quote": "please send the signed form back"},
            },
            "status": "held",
            "waits_for": 0,
            "reason": HOLD,
            "label": "Would add a to-do",
        },
    ]
    with store.transaction() as tx:
        tx.update(
            "changeset", cs_id, {"ops": outcomes, "status": "held"}, review_batches._PM, read_version=found.version
        )
    return cs_id


def test_a_copy_answered_by_keeping_the_person_brings_in_its_own_to_do_naming_them(env):
    """S-1288: the person kept a correspondent once; another message that proposed the same person and a to-do for
    them is settled with that answer, and its to-do comes in owned by the person kept, not left waiting forever."""
    ws, cfg, store = env
    requests = requests_of(store, intake="m")
    first = hold_adds(store, requests[0].id, [named("Correspondent A")])
    second = with_a_to_do_for_them(store, hold_adds(store, requests[1].id, [named("Correspondent A")]))
    finish(store, requests[2:])
    release(store, cfg, first, 0)
    people_to_add.settled_with(store, cfg, first, 0)
    (kept,) = [p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]
    outcomes = store.read().get("changeset", second).data["ops"]
    assert [o["status"] for o in outcomes] == ["undone", "applied"]
    (to_do,) = [r["id"] for r in outcomes[1]["records"] if r["kind"] == "action"]
    assert [o["person"] for o in store.read().get("action", to_do).data["owners"]] == [kept.id]
    assert store.read().get("changeset", second).data["status"] == "applied"


def test_a_copy_answered_no_takes_its_to_do_with_it_and_records_no_second_answer(env):
    ws, cfg, store = env
    requests = requests_of(store, intake="m")
    first = hold_adds(store, requests[0].id, [named("Correspondent A")])
    second = with_a_to_do_for_them(store, hold_adds(store, requests[1].id, [named("Correspondent A")]))
    finish(store, requests[2:])
    decline_held(store, first, 0)
    signals = len(store.read().list("signal"))
    people_to_add.settled_with(store, cfg, first, 0)
    outcomes = store.read().get("changeset", second).data["ops"]
    assert all(o["status"] != "held" for o in outcomes)
    assert not [a for a in store.read().list("action") if a.data["text"] == "Send the signed form back"]
    assert len(store.read().list("signal")) == signals


# ---- one name, two addresses -----------------------------------------------------------------------------------------


SCHOOL, PLUMBER = "chris@school.example.com", "chris@pipes.example.com"


@pytest.fixture
def two_of_a_name(tmp_path):
    """Mail from two people called Chris Taylor, each at an address of their own, and from someone who names one."""
    items = [message("s0", f"Chris Taylor <{SCHOOL}>"), message("s1", f"Chris Taylor <{SCHOOL}>")]
    items += [message("p0", f"Chris Taylor <{PLUMBER}>"), message("o0", who(2))]
    ws, cfg, store = make(tmp_path, items)
    read((ws, cfg, store))
    by_subject = {}
    for r in requests_of(store, intake="m"):
        by_subject[store.read().get("source", r.data["source"]).data["title"]] = r
    held = {}
    for key in ("s0", "s1", "p0", "o0"):
        request = next(r for title, r in by_subject.items() if key in title)
        held[key] = with_a_to_do_for_them(store, hold_adds(store, request.id, [named("Chris Taylor")]))
    yield (ws, cfg, store), held
    store.close()


def waits(store, changeset) -> bool:
    return any(o["status"] == "held" for o in store.read().get("changeset", changeset).data["ops"])


def test_two_addresses_for_one_name_are_two_rows_and_a_yes_to_one_leaves_the_other(two_of_a_name):
    """One yes made one person, and the to-do of the other Chris went in under them."""
    env, held = two_of_a_name
    _, cfg, store = env
    found = {row.address: row for row in rows(env)}
    assert {a: sorted(h.changeset for h in row.holds) for a, row in found.items()} == {
        SCHOOL: sorted([held["s0"], held["s1"]]),
        PLUMBER: [held["p0"]],
        None: [held["o0"]],
    }, "a mention that says no address is nobody's while two have the name"

    release(store, cfg, held["s0"], 0)
    assert people_to_add.settled_with(store, cfg, held["s0"], 0) == 1
    assert not waits(store, held["s1"])
    assert waits(store, held["p0"]) and waits(store, held["o0"])
    assert {row.address for row in rows(env)} == {PLUMBER, None}


def test_a_no_to_one_of_two_with_a_name_is_no_answer_about_the_other(two_of_a_name):
    env, held = two_of_a_name
    _, cfg, store = env
    decline_held(store, held["p0"], 0)
    people_to_add.settled_with(store, cfg, held["p0"], 0)
    assert waits(store, held["s0"]) and waits(store, held["s1"]) and waits(store, held["o0"])


def test_saying_who_one_sender_is_settles_only_what_came_from_their_address(two_of_a_name):
    env, held = two_of_a_name
    _, cfg, store = env
    with store.transaction() as tx:
        reach = {"email": [PLUMBER]}
        made = tx.create("person", {"full_name": "Chris Taylor", "how_to_reach": reach}, review_batches._PM).id
    people_to_add.settle_named(store, cfg, "Chris Taylor", made={"person": made})
    assert not waits(store, held["p0"])
    assert waits(store, held["s0"]) and waits(store, held["s1"]) and waits(store, held["o0"])
    # The to-do that waited on that add names them.
    (to_do,) = [
        r["id"]
        for o in store.read().get("changeset", held["p0"]).data["ops"]
        for r in o.get("records") or []
        if r["kind"] == "action"
    ]
    assert [o["person"] for o in store.read().get("action", to_do).data["owners"]] == [made]


# ---- the screen's path: the list as the app serves it, and each answer ----------------------------------------------


TOKEN = "people-to-add-token"


@pytest.fixture
def served(tmp_path):
    """Three messages from one correspondent each name them; the weekly look offered them too (an offer for the
    address);
    one other message names someone else. The app serves them so an answer is made the way the screen makes it."""
    items = [message(f"a{i}", who(0)) for i in range(3)] + [message("b0", who(1)), message("z0", who(2))]
    ws, cfg, store = make(tmp_path, items)
    read((ws, cfg, store))
    requests = requests_of(store, intake="m")
    changes = [hold_adds(store, r.id, [named("Correspondent A")]) for r in requests[:3]]
    other = hold_adds(store, requests[3].id, [named("Correspondent B")])
    finish(store, requests[4:])
    with store.transaction() as tx:
        offer = tx.create(
            "person_offer",
            {
                "name": "Correspondent A",
                "address": "c0@example.com",
                "why": "Writes to you often.",
                "relation": "your agent",
                "from_them": 3,
                "to_them": 0,
                "status": "offered",
                "offered_at": NOW.isoformat(),
            },
            review_batches._PM,
        ).id
    store.close()
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield app.state.store, client, changes, other, offer


def test_the_list_the_app_serves_has_one_row_for_each_person_with_its_copies_and_its_messages(served):
    store, client, changes, other, offer = served
    people = client.get("/api/knowledge/people").json()["people"]
    assert [p["name"] for p in people] == ["Correspondent A", "Correspondent B"]
    a, b = people
    assert (a["id"], a["offered"], a["copies"], a["address"]) == (offer, True, 3, "c0@example.com")
    assert a["messages"] == ["Subject of a0", "Subject of a1", "Subject of a2"]
    assert (b["offered"], b["copies"], b["hold"]) == (False, 1, {"changeset": other, "op": 0})
    assert a["business"] is False and a["group"] is None
    # Today's one line counts the same people.
    (line,) = [x for x in client.get("/api/today/queue").json() if x["kind"] == "people_offers"]
    assert line["count"] == 2


def test_keeping_the_offered_person_adds_them_once_and_settles_every_message_that_named_them(served):
    store, client, changes, other, offer = served
    assert client.post(f"/api/knowledge/people/{offer}/keep").status_code == 200
    added = [p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]
    assert len(added) == 1 and added[0].data["how_to_reach"]
    assert [h.name for h in people_to_add.holds(store.read())] == ["Correspondent B"]
    assert [p["name"] for p in client.get("/api/knowledge/people").json()["people"]] == ["Correspondent B"]


def test_not_this_one_for_the_offered_person_settles_every_message_that_named_them(served):
    store, client, changes, other, offer = served
    assert client.post(f"/api/knowledge/people/{offer}/not-this-one").status_code == 200
    assert [h.name for h in people_to_add.holds(store.read())] == ["Correspondent B"]
    assert not [p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]


def test_yes_to_a_person_only_messages_name_applies_one_add_and_settles_the_rest(served):
    store, client, changes, other, offer = served
    assert client.post(f"/api/changesets/{other}/ops/0/release", json={"person": None}).status_code == 200
    assert [p.data["full_name"] for p in store.read().list("person") if p.data["full_name"] == "Correspondent B"] == [
        "Correspondent B"
    ]


def test_a_second_click_on_the_same_answer_does_nothing_twice(served):
    store, client, changes, other, offer = served
    assert client.post(f"/api/knowledge/people/{offer}/keep").status_code == 200
    again = client.post(f"/api/knowledge/people/{offer}/keep")
    assert again.status_code == 409
    assert len([p for p in store.read().list("person") if p.data["full_name"] == "Correspondent A"]) == 1
