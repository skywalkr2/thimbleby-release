"""One side's words never reach a conversation on another side (S-2562, S-2563; design 6.18, 6.25), through the routes
the person uses: Ask from a record's page, Continue, then a message on that page. The stand-in assistant answers with a
figure that is on one side only, and every later packet is searched for it. The sides come from
`tests/trust_fixture.py`; people and businesses are made up here."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import provenance
from engine.ai.adapters.stub import set_responder
from engine.sides import side_ids
from tests import trust_fixture as shared
from tests.conftest import without_first_go
from tests.trust_fixture import TOKENS, make

base, env, four = shared.base, shared.env, shared.four

FIGURE = "lantern order pays 40000"
SAYS = "The lantern order pays 40000 for the samples."
MESSAGE = "Write them a short message about it."


def answering(sent: list[str], **more) -> None:
    """The stand-in answers every message with the figure, and what it was sent is kept in `sent`."""

    def respond(task):
        sent.append(f"{task.stable}\n{task.request}")
        quote = task.stable.split("# What this install can do\n", 1)[1].splitlines()[0].strip("- ")
        op = {"op": "answer", "text": SAYS, "cites": [{"quote": quote}], **more}
        return json.dumps({"summary": "Answered.", "ops": [op]})

    set_responder(respond)


@pytest.fixture
def pages(four):  # noqa: F811
    """The app on the workspace of four sides, with someone known on the job, and each packet the assistant was sent."""
    without_first_go(four.ws.config_dir)
    cfg = four.ws.config(env={}, flags={"server.base_path": "/"})
    four.store.close()
    application = create_app(four.ws, cfg, "t", start_worker=False)
    store = application.state.store
    sent: list[str] = []
    answering(sent)
    yield SimpleNamespace(
        c=TestClient(application, headers={"Authorization": "Bearer t"}),
        ws=four.ws, cfg=cfg, store=store, sent=sent, ids=four.ids, held=four.held, me=four.me,
        run=application.state.worker.run_pending,
    )  # fmt: skip
    set_responder(None)


def edit(p, kind: str, record: str, **fields) -> None:
    with p.store.transaction() as tx:
        tx.update(kind, record, fields, shared._T, read_version=tx.get(kind, record).version)


def ask(p, kind: str, record: str, question: str = "What does the lantern order pay?", side: str | None = None) -> str:
    """Ask, opened from a record's page, and then Continue."""
    body = {"question": question, "opened_from": {"kind": kind, "id": record}, **({"side": side} if side else {})}
    asked = p.c.post("/api/ask", json=body)
    assert asked.status_code == 200, asked.text
    p.run()
    going = p.c.post(f"/api/asks/{asked.json()['id']}/continue")
    assert going.status_code == 200 and going.json()["about"] == {"kind": kind, "id": record}
    return asked.json()["id"]


def say(p, kind: str, record: str, message: str = MESSAGE) -> str:
    """A message on a record's page, answered; returns what the assistant was sent for it."""
    said = p.c.post(f"/api/records/{kind}/{record}/conversation", json={"message": message})
    assert said.status_code == 200, said.text
    before = len(p.sent)
    p.run()
    assert len(p.sent) == before + 1, [r.data for r in p.store.read().list("request")][-1]
    return p.sent[-1]


def earlier(packet: str) -> str:
    return packet.split("# Earlier in this conversation\n", 1)[1].split("<question>", 1)[0]


def on(packet: str) -> set[str]:
    return {side for side, token in TOKENS.items() if token in packet}


# ---- Continue on an Ask that read every side ----------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["person", "action"])
def test_continue_keeps_the_question_and_leaves_out_an_answer_that_read_every_side(pages, kind):
    record = getattr(pages.held["job"], kind)
    first = ask(pages, kind, record)
    assert on(pages.sent[0]) == set(TOKENS), "an Ask on no side is the person's own look at everything"
    packet = say(pages, kind, record)
    assert "What does the lantern order pay?" in earlier(packet) and "left out" in earlier(packet)
    assert FIGURE not in packet and on(packet) == {"job"}
    # The person's own screen still shows both.
    turns = pages.c.get(f"/api/records/{kind}/{record}/conversation").json()["turns"]
    assert turns[0]["id"] == first and turns[0]["answer"]["text"] == SAYS
    # The answer to that message kept to the job, so the next message has it, and still not the first.
    last = earlier(say(pages, kind, record, "Shorter, please."))
    assert last.count("left out") == 1 and last.count(FIGURE) == 1


def test_an_answer_that_kept_to_the_records_side_is_still_carried(pages):
    person = pages.held["job"].person
    ask(pages, "person", person, side=pages.ids["job"])
    packet = say(pages, "person", person)
    assert FIGURE in earlier(packet) and "left out" not in earlier(packet)


def test_an_answer_for_one_side_is_left_out_on_the_page_of_someone_on_another(pages):
    person = pages.held["job"].person
    ask(pages, "person", person, side=pages.ids["biza"])
    packet = say(pages, "person", person)
    assert FIGURE not in packet and on(packet) == {"job"}


def test_what_an_answer_left_out_asked_is_left_out_too_and_the_reply_stays(pages):
    person = pages.held["job"].person
    answering(pages.sent, asks="Is 40000 for the clinic right?")
    ask(pages, "person", person)
    packet = say(pages, "person", person, "Yes, that one.")
    assert "clinic" not in packet and FIGURE not in packet
    assert "their reply to your last question, which isn't shown here" in packet


# ---- the record's sides change ------------------------------------------------------------------------------------


def test_the_earlier_turns_of_someone_moved_to_fewer_sides_leave_their_answers_out(pages):
    job, biza = pages.ids["job"], pages.ids["biza"]
    pat = make(pages.store, "person", full_name="Pat Twosides", sides=[job, biza], name_verified=True)
    assert on(say(pages, "person", pat, "What do they owe us?")) == {"job", "biza"}
    assert FIGURE in earlier(say(pages, "person", pat, "And since when?")), "nothing changed, so it is carried"
    edit(pages, "person", pat, sides=[job])
    packet = say(pages, "person", pat)
    assert FIGURE not in packet and earlier(packet).count("left out") == 2 and on(packet) == {"job"}
    # Back on both sides, everything they read is theirs again.
    edit(pages, "person", pat, sides=[job, biza])
    assert earlier(say(pages, "person", pat)).count(FIGURE) == 3


def test_someone_on_no_side_who_is_placed_later_brings_none_of_what_was_read_before(pages):
    pat = make(pages.store, "person", full_name="Pat Nowhere", name_verified=True)
    assert on(say(pages, "person", pat, "Who are they?")) == set(TOKENS)
    assert FIGURE in earlier(say(pages, "person", pat, "And since when?")), "still on no side: their own look"
    edit(pages, "person", pat, sides=[pages.ids["job"]])
    packet = say(pages, "person", pat)
    assert FIGURE not in packet and on(packet) == {"job"}


def test_a_to_do_moved_to_another_side_leaves_the_first_sides_answers_behind(pages):
    todo = pages.held["biza"].action
    say(pages, "action", todo, "What is left?")
    edit(pages, "action", todo, project=pages.ids["job"])
    assert FIGURE not in say(pages, "action", todo)


def test_a_to_do_on_no_side_keeps_its_own_conversation_and_loses_it_once_it_is_filed(pages):
    """What nothing places can't be told, so it is shown only while the conversation is on nothing too."""
    todo = make(pages.store, "action", text="Loose to-do", owners=[{"person": pages.me}])
    say(pages, "action", todo, "What is left?")
    assert FIGURE in earlier(say(pages, "action", todo, "And then?"))
    edit(pages, "action", todo, project=pages.ids["job"])
    assert FIGURE not in say(pages, "action", todo)


def test_a_side_that_is_no_side_any_more_places_no_answer(pages):
    from engine.config import load_config
    from engine.config.yaml_edit import set_key

    job, bizb = pages.ids["job"], pages.ids["bizb"]
    pat = make(pages.store, "person", full_name="Pat Twosides", sides=[job, bizb], name_verified=True)
    say(pages, "person", pat, "What do they owe us?")
    path = pages.ws.config_dir / "workspace.yaml"
    left = [s for s in pages.cfg.workspace.project.sides if s.project != bizb]
    entries = [{"project": s.project, "kind": s.kind} for s in left]
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["project", "sides"], entries), encoding="utf-8")
    pages.cfg.files["workspace"] = load_config(pages.ws.config_dir, env={}).files["workspace"]
    assert bizb not in side_ids(pages.store.read(), pages.cfg)
    assert FIGURE not in say(pages, "person", pat)


# ---- what an answer read -------------------------------------------------------------------------------------------


def test_an_answer_that_read_an_input_since_moved_to_another_side_is_left_out(pages):
    person, source = pages.held["job"].person, pages.held["job"].source
    said = pages.c.post(f"/api/records/person/{person}/conversation", json={"message": "What do they owe us?"}).json()
    pages.run()
    edit(pages, "request", said["id"], pointed={"read": [{"source": source}], "unread": []})
    assert FIGURE in earlier(say(pages, "person", person, "And since when?"))
    edit(pages, "source", source, projects=[pages.ids["biza"]])
    assert earlier(say(pages, "person", person)).count("left out") == 1


def test_an_answer_written_before_this_rule_goes_with_the_one_it_was_shown(pages):
    """A run of an earlier version was sent the answer that is left out now, and may have repeated it."""
    person = pages.held["job"].person
    ask(pages, "person", person)
    say(pages, "person", person, "And since when?")
    second = pages.c.get(f"/api/records/person/{person}/conversation").json()["turns"][1]["id"]
    kept = dict(pages.store.read().get("request", second).data["provenance"])
    assert kept.pop("earlier_checked") is True
    edit(pages, "request", second, provenance=kept)
    assert FIGURE not in say(pages, "person", person)


def test_an_answer_with_nothing_kept_of_what_its_run_read_is_left_out(pages):
    person = pages.held["job"].person
    ask(pages, "person", person, side=pages.ids["job"])
    first = pages.c.get(f"/api/records/person/{person}/conversation").json()["turns"][0]["id"]
    edit(pages, "request", first, provenance=None)
    assert FIGURE not in say(pages, "person", person)


def test_what_was_learned_from_an_ask_isnt_placed_by_the_record_it_is_continued_on(pages):
    person = pages.held["job"].person
    first = ask(pages, "person", person)
    lesson = make(
        pages.store, "lesson", text="The clinic pays late", origin="assistant", status="active", activated="input",
        kept_at="2026-10-19T09:00:00+00:00",
        learned_at="2026-10-19T09:00:00+00:00", evidence={"request": first, "quote": "pays"},
    )  # fmt: skip
    assert "The clinic pays late" not in say(pages, "person", person)
    view = pages.store.read()
    assert provenance.knowledge_sides(view, pages.cfg, view.get("lesson", lesson)) == frozenset()


# ---- someone with no side of their own -----------------------------------------------------------------------------


def business(p, side: str | None, **more) -> str:
    return make(p.store, "organization", name="Quarry Fold", **({"side": p.ids[side]} if side else {}), **more)


def reads(p, person: str) -> tuple[set[str], set[str], dict]:
    """What the assistant is sent for a question on a person's page, what the search looks in and what its page says."""
    packet = say(p, "person", person, "What do they owe us?")
    looks = provenance.search_sides(p.store, p.cfg, {"task": "ask", "about": {"kind": "person", "id": person}})
    names = {i: side for side, i in p.ids.items()}
    said = p.c.get("/api/disclosure", params={"kind": "conversation", "record_kind": "person", "record_id": person})
    return on(packet), {names[s] for s in looks} if looks is not None else set(TOKENS), said.json()


def test_someone_known_only_by_their_business_is_on_its_side(pages):
    pat = make(pages.store, "person", full_name="Tess Brannock", org=business(pages, "job"), name_verified=True)
    packet, search, said = reads(pages, pat)
    assert packet == search == {"job"}
    assert said["side"] == pages.ids["job"] and said["spans_every_side"] is False


def test_someone_known_only_by_their_business_is_named_on_no_other_sides_work(pages):
    pat = make(pages.store, "person", full_name="Tess Brannock", org=business(pages, "job"), name_verified=True)
    free = make(pages.store, "person", full_name="Wren Tolliver", name_verified=True)
    there = say(pages, "action", pages.held["job"].action)
    assert "Tess Brannock" in there
    other = say(pages, "action", pages.held["biza"].action)
    assert "Tess Brannock" not in other and "Quarry Fold" not in other and pat not in other
    assert "Wren Tolliver" in other and free in other, "someone nothing places is general"


def test_the_users_own_page_reads_every_side_whatever_business_is_theirs(pages):
    edit(pages, "person", pages.me, org=business(pages, "job"))
    packet, search, said = reads(pages, pages.me)
    assert packet == search == set(TOKENS) and said["spans_every_side"] is True


def test_someone_known_only_by_their_team_is_on_its_side_whoever_names_whom(pages):
    team = make(pages.store, "team", name="Bench")
    make(pages.store, "person", full_name="Pat One", sides=[pages.ids["biza"]], team=team, name_verified=True)
    named = make(pages.store, "person", full_name="Pat Two", team=team, name_verified=True)
    assert reads(pages, named)[:2] == ({"biza"}, {"biza"})
    listed = make(pages.store, "person", full_name="Pat Three", name_verified=True)
    edit(pages, "team", team, members=[listed])
    assert reads(pages, listed)[:2] == ({"biza"}, {"biza"})


def test_memberships_place_someone_and_two_of_them_are_two_sides(pages):
    job, biza = pages.ids["job"], pages.ids["biza"]
    one = make(pages.store, "person", full_name="Pat One", memberships=[{"side": job}], name_verified=True)
    assert reads(pages, one)[:2] == ({"job"}, {"job"})
    # A business elsewhere doesn't add a side to someone whose memberships say which they are on.
    held = [{"side": job, "org": business(pages, None)}, {"side": biza}]
    two = make(pages.store, "person", full_name="Pat Two", memberships=held, name_verified=True)
    packet, search, said = reads(pages, two)
    assert packet == search == {"job", "biza"} and said["spans_every_side"] is False


def test_a_business_on_two_sides_places_its_people_on_those_two(pages):
    org = business(pages, None)
    for side in ("job", "bizb"):
        make(pages.store, "project", name=f"Work {side}", parent=pages.ids[side], organization=org)
    pat = make(pages.store, "person", full_name="Tess Brannock", org=org, name_verified=True)
    assert reads(pages, pat)[:2] == ({"job", "bizb"}, {"job", "bizb"})


def test_a_business_whose_side_cant_be_told_reads_no_side_and_one_on_none_reads_everything(pages):
    loose = make(pages.store, "project", name="Loose top project")
    lost = business(pages, None)
    edit(pages, "project", loose, organization=lost)
    pat = make(pages.store, "person", full_name="Tess Brannock", org=lost, name_verified=True)
    packet, _, said = reads(pages, pat)
    assert packet == set() and said["spans_every_side"] is False
    nowhere = make(pages.store, "organization", name="Nobody yet")
    kit = make(pages.store, "person", full_name="Kit Nowhere", org=nowhere, name_verified=True)
    packet, search, said = reads(pages, kit)
    assert packet == search == set(TOKENS) and said["spans_every_side"] is True


def test_a_rule_or_a_team_about_people_known_only_by_their_business_is_on_its_side(pages):
    pat = make(pages.store, "person", full_name="Tess Brannock", org=business(pages, "job"), name_verified=True)
    rule = make(
        pages.store, "rule", name="tess", text="Never chase Tess", origin="person", applies_to={"people": [pat]}
    )
    team = make(pages.store, "team", name="Bench", members=[pat])
    assert on(say(pages, "rule", rule)) == {"job"} and on(say(pages, "team", team)) == {"job"}


# ---- someone added from work ---------------------------------------------------------------------------------------


NOTE = "Tess Brannock from Quarry Fold joins the order."


def added(p, *, project: str | None = None, both: tuple[str, str] | None = None, org: str | None = "Quarry Fold"):
    """The person the assistant adds from a note handed in on a project, on none, or beside an input on two sides."""
    op = {"op": "person.add", "full_name": "Tess Brannock", **({"org": org} if org else {})}
    set_responder(lambda task: p.sent.append(task.request) or json.dumps({"summary": "Added.", "ops": [op]}))
    if both:
        source = make(
            p.store, "source", received_at="2026-10-19T09:00:00+00:00", kind="pasted", title="A note",
            content_hash="n" * 64, trust="trusted", sensitivity="internal", projects=list(both),
        )  # fmt: skip
        make(
            p.store, "request", task="notes", note=NOTE, source=source, origin="pm", state="queued",
            created_at="2026-10-19T09:00:00+00:00",
        )  # fmt: skip
    else:
        handed = p.c.post("/api/handin", json={"note": NOTE, "project": project})
        assert handed.status_code == 200, handed.text
    p.run()
    answering(p.sent)
    people = [x for x in p.store.read().list("person") if x.data["full_name"] == "Tess Brannock"]
    assert len(people) == 1, [(c.data["ops"]) for c in p.store.read().list("changeset")]
    return {"id": people[0].id, **people[0].data}


def test_someone_added_from_work_on_one_side_is_on_that_side(pages):
    person = added(pages, project=pages.ids["job"])
    assert person["sides"] == [pages.ids["job"]] and person["side"] == "business"
    assert reads(pages, person["id"])[:2] == ({"job"}, {"job"})


def test_someone_added_from_work_on_two_sides_or_on_none_is_given_no_side(pages):
    both = added(pages, org=None, both=(pages.ids["job"], pages.ids["biza"]))
    assert not both.get("sides") and not both.get("side")


def test_someone_added_from_a_note_on_no_side_is_given_no_side(pages):
    assert not added(pages, org=None).get("sides")


def test_someone_added_with_a_business_kept_on_another_side_is_not_put_on_the_works_side(pages):
    org = business(pages, "biza")
    person = added(pages, project=pages.ids["job"], org=org)
    assert person["org"] == org and not person.get("sides")
    assert reads(pages, person["id"])[:2] == ({"biza"}, {"biza"})


def test_no_word_of_the_packet_names_a_side_that_was_left_out(pages):
    person = pages.held["job"].person
    ask(pages, "person", person)
    left = next(line for line in earlier(say(pages, "person", person)).splitlines() if "left out" in line)
    assert not re.search(r"Trade|PRJ-", left)
