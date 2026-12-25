"""A pasted list of people (design 7.8): everyone in it is added, however long it is; someone on file already gets what
their line says, as the add form's "That's them" does; and when several people have the name, the person picks which."""

import pytest

from engine import sides
from tests import test_person_look as looks
from tests.test_likely_same import held, person

env = looks.env


def paste(env, text, **more):
    done = env[3].post("/api/setup/people-paste", json={"text": text, **more})
    assert done.status_code == 200, done.text
    return done.json()


def asked(env, text, **more):
    seen = env[3].post("/api/setup/people-paste/preview", json={"text": text, **more})
    assert seen.status_code == 200, seen.text
    return seen.json()["people"]


@pytest.fixture
def work(env):
    """A side of work, set up as the walkthrough does it, and the person's own life."""
    made = env[3].post("/api/setup/work", json={"choice": "work", "name": "Harbour Books", "kind": "business"})
    assert made.status_code == 200, made.text
    cfg = env[0].config(env={})
    home = sides.personal_project(env[2].read(), cfg)
    return next(s.project for s in sides.side_list(env[2].read(), cfg) if s.project != home), home


def test_a_list_of_260_people_adds_all_of_them(env):
    letters = "abcdefghijklmnopqrstuvwxyz"
    names = [f"Kin{a}{b} Marrow" for a in letters[:10] for b in letters]
    text = "\n".join(
        [*(f"{n} <{n.split()[0].lower()}@example.com>, a very old friend of the family" for n in names), "12345"]
    )
    before = {p.id for p in env[2].read().list("person")}
    assert len(asked(env, text)) == 260
    done = paste(env, text)
    assert done["added"] == names and done["left_out"] == ["12345"]
    assert len({p.id for p in env[2].read().list("person")} - before) == 260


def test_the_same_person_gets_the_side_the_part_and_the_address_the_line_gave(env, work):
    job, home = work
    first = person(env, "Wanda Pell", "wanda@home.example.com", sides=[home], side="personal")
    text = "Wanda Pell <wanda@press.example.com>, the printer"
    done = paste(env, text, sides=[job], answers={"0": "same"})
    assert done["updated"] == ["Wanda Pell"] and done["added"] == done["skipped"] == done["asked"] == []
    data = held(env, first)
    assert set(data["sides"]) == {home, job}
    assert data["how_to_reach"]["email"] == ["wanda@home.example.com", "wanda@press.example.com"]
    membership = next(m for m in data["memberships"] if m["side"] == job)
    assert [r["name"] for r in membership["roles"]] == ["the printer"]


def test_the_same_person_on_the_personal_side_gets_how_they_relate(env, work):
    _, home = work
    first = person(env, "Wanda Pell", sides=[home], side="personal")
    assert paste(env, "Wanda Pell, my cousin", sides=[home], answers={"0": "same"})["updated"] == ["Wanda Pell"]
    assert held(env, first)["relation"] == "my cousin"


def test_someone_known_by_their_address_gets_the_side_with_no_question(env, work):
    job, home = work
    first = person(env, "Wanda Pell", "wanda@home.example.com", sides=[home], side="personal")
    text = "Wanda Pell <wanda@home.example.com>"
    assert paste(env, text, sides=[job])["updated"] == ["Wanda Pell"]
    assert set(held(env, first)["sides"]) == {home, job}
    assert paste(env, text, sides=[job])["skipped"] == ["Wanda Pell"], "nothing new the second time"


def test_someones_address_with_another_name_is_asked_about_and_the_answer_gives_the_side(env, work):
    """An address can be two people's, so another name beside it is a question, never taken for the one on file."""
    job, home = work
    first = person(env, "Wanda Pell", "wanda@home.example.com", sides=[home], side="personal")
    text = "W. Pell <wanda@home.example.com>"
    waits = paste(env, text, sides=[job])
    assert waits["asked"] == ["W. Pell"] and waits["waiting"] == text and held(env, first)["sides"] == [home]
    assert paste(env, text, sides=[job], answers={"0": "same"})["updated"] == ["W. Pell"]
    assert set(held(env, first)["sides"]) == {home, job}


def test_with_two_people_of_the_name_the_person_picks_which_and_only_that_one_changes(env, work):
    job, home = work
    first = person(env, "Wanda Pell", "one@example.com", sides=[home], side="personal")
    second = person(env, "Wanda Pell", "two@example.com", sides=[home], side="personal")
    text = "Wanda Pell <three@example.com>, the printer"
    (row,) = asked(env, text, sides=[job])
    assert {m["key"] for m in row["matches"]} == {first, second}
    # The same person, with two to choose from, doesn't say which: nothing is saved, and the line is given back.
    waits = paste(env, text, sides=[job], answers={"0": "same"})
    assert waits["asked"] == ["Wanda Pell"] and waits["waiting"] == text
    assert held(env, second)["how_to_reach"]["email"] == ["two@example.com"]
    assert paste(env, text, sides=[job], answers={"0": second})["updated"] == ["Wanda Pell"]
    assert held(env, second)["how_to_reach"]["email"] == ["two@example.com", "three@example.com"]
    assert set(held(env, second)["sides"]) == {home, job}
    assert held(env, first)["how_to_reach"]["email"] == ["one@example.com"] and held(env, first)["sides"] == [home]


def test_a_name_that_is_a_contact_further_down_the_same_list_keeps_what_its_line_said(env, work):
    _, home = work
    text = "Wanda Pell, my cousin\nWanda Pell <wanda@example.com>"
    row, _contact = asked(env, text, sides=[home])
    done = paste(env, text, sides=[home], answers={"0": row["matches"][0]["key"]})
    assert done["added"] == ["Wanda Pell"] and done["updated"] == ["Wanda Pell"]
    (only,) = [p for p in env[2].read().list("person") if p.data["full_name"] == "Wanda Pell"]
    assert only.data["relation"] == "my cousin" and only.data["how_to_reach"]["email"] == ["wanda@example.com"]


def test_the_persons_own_line_among_their_contacts_changes_nothing(env, work):
    job, _ = work
    me = env[1].workspace.user.person
    mine = "me@example.com"
    assert env[3].post(f"/api/people/{me}", json={"how_to_reach": {"email": [mine]}}).status_code == 200
    before = held(env, me)
    own = before["full_name"]
    assert paste(env, f"{own} <{mine}>, the boss", sides=[job])["skipped"] == [own]
    other = f"Someone Typed <{mine}>, the boss"
    assert paste(env, other, sides=[job])["asked"] == ["Someone Typed"]
    assert paste(env, other, sides=[job], answers={"0": "same"})["skipped"] == ["Someone Typed"]
    assert held(env, me) == before


def test_people_already_on_file_go_on_the_side_the_list_is_for_and_the_preview_says_so_first(env, work):
    """The list pasted a second time under another side: the preview says each will be put on it, and both then are on
    both; pasted once more it changes nothing, and the preview says that too."""
    job, home = work
    text = "Olive Oakden <olive@example.com>, my cousin\nPerry Tansel <perry@example.com>"
    assert paste(env, text, sides=[home])["added"] == ["Olive Oakden", "Perry Tansel"]
    again = text.replace("my cousin", "buyer")
    seen = asked(env, again, sides=[job])
    assert [(p["kind"], p["gains"], p["stays"]) for p in seen] == [("on_file", "side", None)] * 2
    assert paste(env, again, sides=[job])["updated"] == ["Olive Oakden", "Perry Tansel"]
    people = {p.data["full_name"]: p.data for p in env[2].read().list("person")}
    assert all(set(people[n]["sides"]) == {home, job} for n in ("Olive Oakden", "Perry Tansel"))
    member = next(m for m in people["Olive Oakden"]["memberships"] if m["side"] == job)
    assert [r["name"] for r in member["roles"]] == ["buyer"] and people["Olive Oakden"]["relation"] == "my cousin"
    seen = asked(env, again, sides=[job])
    assert [(p["kind"], p["gains"], p["stays"]) for p in seen] == [("on_file", None, None)] * 2
    assert paste(env, again, sides=[job])["skipped"] == ["Olive Oakden", "Perry Tansel"]


def test_a_relation_that_differs_from_the_one_on_file_stays_and_is_said_never_listed_as_updated(env, work):
    job, home = work
    first = person(env, "Olive Oakden", "olive@example.com", sides=[home], side="personal", relation="my aunt")
    text = "Olive Oakden <olive@example.com>, my sister"
    (seen,) = asked(env, text, sides=[home])
    assert (seen["gains"], seen["stays"]) == (None, "my aunt")
    done = paste(env, text, sides=[home])
    assert (done["updated"], done["skipped"]) == ([], ["Olive Oakden"])
    assert done["kept"] == [{"name": "Olive Oakden", "stays": "my aunt"}]
    assert held(env, first)["relation"] == "my aunt"


def test_the_part_a_line_gives_is_kept_for_its_own_side_whatever_they_are_on_another(env, work):
    """What someone does on one side is no reason to drop what the list says they do on the next one, and what they
    already do on that side stays."""
    job, home = work
    more = env[3].post("/api/setup/work", json={"choice": "work", "name": "Tide Press", "kind": "business"})
    assert more.status_code == 200, more.text
    cfg = env[0].config(env={})
    second = next(s.project for s in sides.side_list(env[2].read(), cfg) if s.project not in (home, job))
    line = "Olive Oakden <olive@example.com>, {}"
    paste(env, line.format("buyer"), sides=[job])
    assert paste(env, line.format("the printer"), sides=[second])["kept"] == []
    (them,) = [p for p in env[2].read().list("person") if p.data["full_name"] == "Olive Oakden"]
    parts = {m["side"]: [r["name"] for r in m["roles"]] for m in them.data["memberships"]}
    assert parts[second] == ["the printer"] and them.data["role"] == "buyer"
    (seen,) = asked(env, line.format("driver"), sides=[second])
    assert (seen["gains"], seen["stays"]) == (None, "the printer")
    assert paste(env, line.format("driver"), sides=[second])["kept"] == [
        {"name": "Olive Oakden", "stays": "the printer"}
    ]


def test_a_part_goes_on_a_side_they_are_on_with_none_said_yet(env, work):
    job, home = work
    first = person(env, "Olive Oakden", "olive@example.com", sides=[home, job], side="both")
    text = "Olive Oakden <olive@example.com>, buyer"
    (seen,) = asked(env, text, sides=[job])
    assert seen["gains"] == "details"
    assert paste(env, text, sides=[job])["updated"] == ["Olive Oakden"]
    member = next(m for m in held(env, first)["memberships"] if m["side"] == job)
    assert [r["name"] for r in member["roles"]] == ["buyer"]
    assert paste(env, text, sides=[job])["skipped"] == ["Olive Oakden"]
