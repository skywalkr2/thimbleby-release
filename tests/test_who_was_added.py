"""Who the assistant adds to People by itself: people under their names, marked as added until the person has looked,
and taken back one at a time for good."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from engine import change_rows, contact_tally, person_look
from engine.storage import WriteContext
from tests.test_people_suggestions import fake_reads_mail  # noqa: F401
from tests.test_person_look import NOW, busy, entries, env, message, offer_all, refresh  # noqa: F401

_W = WriteContext(actor="pm", trust="trusted", op="test")


def write_to(env, people, *, sent=3, at=NOW + timedelta(hours=1)):  # noqa: F811
    """The person's mail with these correspondents (`(name, address)`): each has written, and been written to."""
    ws, cfg, store, _ = env
    shown = [f"{name} <{address}>" if name else address for name, address in people]
    cfg.watch.sources[0].settings["items"] = busy(
        [message(f"w{n}{i}", who) for n, who in enumerate(shown) for i in range(sent)]
    )
    refresh(ws, store, cfg, "m", at)
    return {c.address: c for c in contact_tally.tally(store, cfg)}


def listed(client):
    return {p["name"]: p for p in client.get("/api/people").json() if not p["unlisted"] and not p["is_pm"]}


def test_an_address_with_no_name_is_left_out_until_a_name_is_known_and_then_added_under_it(env):  # noqa: F811
    ws, cfg, store, client = env
    write_to(
        env,
        [
            (None, "hollis@example.com"),
            ("sam.k+4f9a1c7e", "sam.k+4f9a1c7e@example.com"),
            ("Dana Ortiz", "info@example.com"),
        ],
    )
    offer_all(env, [("Hollis", "hollis@example.com"), ("Dana Ortiz", "info@example.com")])
    assert "Dana Ortiz" in listed(client) and "Hollis" not in listed(client)
    assert "hollis@example.com" not in str([r.data.get("asked_about") for r in entries(store, "request")])
    write_to(env, [("Hollis Reed", "hollis@example.com")], at=NOW + timedelta(days=1))
    offer_all(env, [("Hollis Reed", "hollis@example.com")], at=NOW + timedelta(days=8))
    assert listed(client)["Hollis Reed"]["how_to_reach"] == {"email": ["hollis@example.com"]}


@pytest.mark.parametrize(
    ("name", "address", "business"),
    [
        ("Fern House", "orders@fernhouse.example", True),
        ("Marlow Plumbing", "hello@example.com", True),
        ("Hollis Marsh", "hollis@hollismarsh.example", False),
        ("Hollis Marsh", "info@example.com", False),
    ],
)
def test_a_name_is_a_businesss_by_its_words_or_by_being_its_domains(name, address, business):
    assert contact_tally.is_a_business(name, address, {"plumbing"}) is business


def test_a_name_found_later_goes_on_the_entry_an_address_was_kept_under(env):  # noqa: F811
    _, cfg, store, client = env
    write_to(env, [("Hollis Reed", "hollis@example.com")])
    with store.transaction() as tx:
        kept = {"full_name": "hollis@example.com", "unlisted": True, "how_to_reach": {"email": ["hollis@example.com"]}}
        held = tx.create("person", kept, _W).id
    offer_all(env, [("Hollis Reed", "hollis@example.com")])
    assert listed(client)["Hollis Reed"]["id"] == held, "the same entry, so what they owe stays theirs"


def test_who_was_added_is_new_with_why_until_the_person_opens_or_changes_the_entry(env):  # noqa: F811
    _, _, store, client = env
    counts = write_to(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    offer_all(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    dana, pat = (listed(client)[n] for n in ("Dana Ortiz", "Pat Lee"))
    assert dana["is_new"] and dana["added_after"] == counts["info@example.com"].to_them > 0
    assert client.get("/api/waiting").json()["people"]["total"] == 2
    assert client.post(f"/api/people/{dana['id']}/seen").status_code == 200
    assert client.post(f"/api/people/{pat['id']}", json={"role": "Editor"}).status_code == 200
    after = listed(client)
    assert not after["Dana Ortiz"]["is_new"] and not after["Pat Lee"]["is_new"]
    assert after["Dana Ortiz"]["added_after"] == dana["added_after"], "the entry keeps saying where it came from"
    assert client.get("/api/waiting").json()["people"]["total"] == 0


def test_looking_at_the_list_ends_new_for_all_of_them_and_says_who_added_them_for_a_week_more(env):  # noqa: F811
    _, _, store, client = env
    write_to(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    offer_all(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    people = listed(client)
    assert all(people[n]["is_new"] and people[n]["says_added"] for n in ("Dana Ortiz", "Pat Lee"))
    waiting = client.get("/api/waiting").json()["people"]
    seen = [p["id"] for p in people.values()] + ["PER-nobody"]
    assert client.post("/api/people-seen", json={"people": seen}).status_code == 200
    people = listed(client)
    assert not any(p["is_new"] for p in people.values()), people
    assert people["Dana Ortiz"]["says_added"], "who added them, with Undo, stays a while"
    assert waiting != client.get("/api/waiting").json()["people"], "the menu counts nobody new"
    kept = store.read().get("person", people["Dana Ortiz"]["id"]).data
    first = date.fromisoformat(str(kept["seen_at"]))
    assert person_look.says_added(kept, first + timedelta(days=6))
    assert not person_look.says_added(kept, first + timedelta(days=7))


def test_someone_the_person_added_or_who_was_there_before_is_never_new(env):  # noqa: F811
    _, _, store, client = env
    assert client.post("/api/people", json={"full_name": "Robin Vale"}).status_code == 200
    assert all(p["is_new"] is None and p["added_after"] is None for p in listed(client).values())
    robin = listed(client)["Robin Vale"]["id"]
    assert client.post(f"/api/people/{robin}/take-back").status_code == 409
    assert "Robin Vale" in listed(client)


def test_undo_takes_one_of_them_back_for_good_and_leaves_the_others(env):  # noqa: F811
    ws, cfg, store, client = env
    write_to(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    request = offer_all(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    dana = listed(client)["Dana Ortiz"]["id"]
    done = client.post(f"/api/people/{dana}/take-back").json()
    assert "Dana Ortiz" not in listed(client) and "Pat Lee" in listed(client)
    assert [s.data["refs"] for s in store.read().list("signal") if s.data["kind"] == "discarded"] == [[dana]]
    assert not [r for r in store.read().list("request") if r.data["task"] == "learn-correction"]
    write_to(
        env,
        [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")],
        sent=6,
        at=NOW + timedelta(days=1),
    )
    assert all(c.address != "info@example.com" for c, _ in person_look.shown_contacts(store, cfg))
    # The toast's own Undo brings them back.
    assert client.post(f"/api/changesets/{done['changeset']}/undo", json={}).status_code == 200
    assert "Dana Ortiz" in listed(client)
    # Opening an entry is no change of it: the whole look can still be taken back.
    client.post(f"/api/people/{dana}/seen")
    look = store.read().get("request", request).data["changeset"]
    undone = client.post(f"/api/changesets/{look}/undo", json={})
    assert undone.status_code == 200 and not undone.json().get("skipped"), undone.json()
    assert not {"Dana Ortiz", "Pat Lee"} & set(listed(client))


def test_undo_of_someone_a_to_do_names_leaves_the_to_do_theirs_and_people_without_them(env):  # noqa: F811
    _, cfg, store, client = env
    write_to(env, [("Dana Ortiz", "info@example.com")])
    offer_all(env, [("Dana Ortiz", "info@example.com")])
    dana = listed(client)["Dana Ortiz"]["id"]
    with store.transaction() as tx:
        todo = tx.create(
            "action", {"text": "Send the lantern sizes", "owners": [{"person": dana}], "status": "open"}, _W
        ).id
    assert client.post(f"/api/people/{dana}/take-back").status_code == 200
    assert "Dana Ortiz" not in listed(client)
    assert store.read().get("action", todo).data["owners"][0]["person"] == dana


def test_what_the_assistant_did_names_everyone_it_added(env):  # noqa: F811
    _, cfg, store, client = env
    write_to(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    request = offer_all(env, [("Dana Ortiz", "info@example.com"), ("Pat Lee", "pat.lee@example.com")])
    found = client.get(f"/api/changes/{request}").json()
    (row,) = [o for o in found["changeset"]["ops"] if o["op"] == "person.offer"]
    assert row["title"] == "Dana Ortiz, Pat Lee"
    look = store.read().get("request", request).data
    change = store.read().get("changeset", look["changeset"]).data
    assert not change_rows.hidden(look, change, cfg), "it is a row, though nobody asked for the look"
    assert change_rows.hidden(look, {**change, "ops": []}, cfg), "a look that added nobody is not"


def test_remove_takes_out_someone_who_was_added_too(env):  # noqa: F811
    _, _, _, client = env
    write_to(env, [("Dana Ortiz", "info@example.com")])
    offer_all(env, [("Dana Ortiz", "info@example.com")])
    dana = listed(client)["Dana Ortiz"]["id"]
    assert client.post(f"/api/people/{dana}/remove").status_code == 200
    assert "Dana Ortiz" not in listed(client)
