"""Merging two to-dos loses nothing the closed one held (design 7.5): what the kept one hasn't is taken over, what both
can hold is joined, and where only one value can stand the kept one's does and its notes say the other's. A day still to
be checked stays one, and the to-do merged away makes no next occurrence. Undo puts both back. Names and ids come from
the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import merged_todo
from engine.origin import outside_words
from engine.records import Action
from engine.storage import WriteContext
from engine.texts import new_version, read_text, versions
from tests.test_done_tab import ME, OTHER, api, make, make_input  # noqa: F401
from tests.test_open_items import TODAY
from tests.test_repeating_todos import WEEKLY

SOON, LATER = (TODAY + timedelta(days=3)).isoformat(), (TODAY + timedelta(days=9)).isoformat()
WORDS = "Order the sample copies for the reviewers"
QUOTE = {"source": "note", "quote": "please order the sample copies"}
RULE = {"rule": "FREQ=WEEKLY;BYDAY=FR", "phrase": WEEKLY, "start": SOON}


def held(store, action: str) -> dict:
    return store.read().get("action", action).data


def merge(client, store, kept: str, other: str) -> str:
    versions = {
        "read_version": store.read().get("action", kept).version,
        "other_version": store.read().get("action", other).version,
    }
    done = client.post(f"/api/actions/{kept}/merge", json={"other": other, **versions})
    assert done.status_code == 200, done.text
    return done.json()["changeset"]


def two(store, mine: dict, theirs: dict) -> tuple[str, str]:
    return make(store, WORDS, **mine), make(store, f"{WORDS} today", **theirs)


def test_every_field_of_a_to_do_has_a_rule_for_a_merge():
    ruled = [
        *merged_todo.DAY,
        *merged_todo.REPLY,
        *merged_todo.ONE,
        *merged_todo.JOINED,
        *merged_todo.OWN_RULE,
        *merged_todo.STAYS,
    ]
    assert len(ruled) == len(set(ruled)), "a field has one rule"
    assert set(ruled) - {"id"} == set(Action.model_fields) - {"id"}


def test_the_kept_to_do_takes_what_only_the_other_one_held_and_undo_puts_both_back(api):
    client, store, _ = api
    theirs = {
        "due": SOON,
        "due_check": True,
        "due_words": "in three days or so",
        "reply_owed": True,
        "asker": OTHER,
        "promised_to": [OTHER],
        "remind_at": f"{SOON}T16:00:00+00:00",
        "effort_minutes": 45,
        "lead_days": 2,
        "repeat": RULE,
        "said_by": OTHER,
        "evidence": QUOTE,
        "basis": "said",
        "told": {OTHER: TODAY.isoformat()},
        "news": [{"on": TODAY.isoformat(), "text": "The paper is in"}],
        "notes": "Ask for the matt paper.",
    }
    kept, other = two(store, {}, theirs)
    before = held(store, kept), held(store, other)
    change = merge(client, store, kept, other)
    now = held(store, kept)
    for name in set(theirs) - {"notes", "remind_at", "evidence", "news"}:
        assert now[name] == before[1][name], name
    assert now["due_check"] is True, "a day still to be checked stays one"
    assert now["remind_at"] == before[1]["remind_at"]
    assert now["evidence"]["quote"] == QUOTE["quote"] and [n["text"] for n in now["news"]] == ["The paper is in"]
    assert "Ask for the matt paper." in now["notes"]
    assert held(store, other)["status"] == "dropped"
    assert client.post(f"/api/changesets/{change}/undo", json={"ops": None}).status_code == 200
    assert (held(store, kept), held(store, other)) == before


def test_whom_it_was_promised_to_is_both_and_every_quote_is_kept(api):
    client, store, _ = api
    third = next(p.id for p in store.read().list("person") if p.id not in (ME, OTHER))
    mine = {"promised_to": [OTHER], "evidence": {"source": "note", "quote": "I will order them"}}
    kept, other = two(store, mine, {"promised_to": [third, OTHER], "evidence": QUOTE})
    merge(client, store, kept, other)
    now = held(store, kept)
    assert now["promised_to"] == [OTHER, third]
    assert now["evidence"]["quote"] == "I will order them"
    assert [e["quote"] for e in now["also_said"]] == [QUOTE["quote"]]


def test_where_both_say_something_else_the_kept_ones_stays_and_the_notes_say_the_others(api):
    client, store, _ = api
    mine = {"due": SOON, "effort_minutes": 30, "lead_days": 1, "reply_owed": True, "asker": ME}
    theirs = {"due": LATER, "effort_minutes": 90, "lead_days": 4, "reply_owed": True, "asker": OTHER}
    kept, other = two(store, mine, theirs)
    merge(client, store, kept, other)
    now = held(store, kept)
    assert {name: now[name] for name in mine} == mine
    asker = store.read().get("person", OTHER).data
    told = now["notes"].splitlines()[-1]
    assert "90 minutes" in told and "4 working days" in told
    assert any(name and name in told for name in (asker.get("short_name"), asker["full_name"]))
    assert str((TODAY + timedelta(days=9)).day) in told, "the later day the other one had"


@pytest.mark.parametrize(
    ("mine", "theirs", "due", "check"),
    [
        ((LATER, False), (SOON, False), SOON, False),  # a deadline is never pushed back
        ((LATER, False), (SOON, True), LATER, False),  # an unsure day never replaces a certain one
        ((SOON, True), (LATER, False), LATER, False),  # and a certain one replaces an unsure one
        ((LATER, True), (SOON, True), SOON, True),
        ((SOON, True), (SOON, False), SOON, False),
    ],
)
def test_the_day_that_stands_and_whether_it_is_sure_go_together(api, mine, theirs, due, check):
    client, store, _ = api
    fields = [{"due": d, "due_check": c} for d, c in (mine, theirs)]
    kept, other = two(store, *fields)
    merge(client, store, kept, other)
    now = held(store, kept)
    assert (now["due"], now["due_check"]) == (due, check)
    lost = next((d for d, _ in (mine, theirs) if d != due), None)
    assert lost is None or str(int(lost[-2:])) in now["notes"], "the day that went is in the notes"


def test_merging_in_a_repeating_to_do_goes_on_repeating_and_makes_no_second_one(api):
    client, store, _ = api
    kept, other = two(store, {"due": SOON}, {"due": SOON, "repeat": RULE})
    before = {a.id for a in store.read().list("action")}
    merge(client, store, kept, other)
    assert {a.id for a in store.read().list("action")} == before, "the one merged away makes no next one"
    assert held(store, kept)["repeat"] == held(store, other)["repeat"]
    assert client.post(f"/api/actions/{kept}/status", json={"status": "done"}).status_code == 200
    (made,) = [a for a in store.read().list("action") if a.id not in before]
    assert made.data["occurrence_of"] == other and made.data["status"] == "open"


def test_two_that_repeat_differently_keep_the_kept_ones_and_say_the_others(api):
    client, store, _ = api
    monthly = {"rule": "FREQ=MONTHLY;BYMONTHDAY=1", "phrase": "every month on the 1st", "start": LATER}
    kept, other = two(store, {"due": SOON, "repeat": RULE}, {"due": SOON, "repeat": monthly})
    count = len(store.read().list("action"))
    merge(client, store, kept, other)
    now = held(store, kept)
    assert now["repeat"]["rule"] == RULE["rule"] and monthly["phrase"] in now["notes"]
    assert len(store.read().list("action")) == count


def test_a_merge_teaches_only_that_the_two_were_one(api):
    """Closing the one merged away is no answer to whether its reply was needed."""
    client, store, _ = api
    kept, other = two(store, {}, {"reply_owed": True, "asker": OTHER})
    merge(client, store, kept, other)
    assert "no_reply_needed" not in [s.data["kind"] for s in store.read().list("signal")]


# ---- the work written for the one merged away ----------------------------------------------------------------------

_MINE = WriteContext("pm", "trusted", "test")
_MAIL = WriteContext("engine", "untrusted", "test.mail")
LETTER = "Dear reviewers,\n\nthe sample copies leave on Friday.\n"


def drafted(store, action: str, text: str = LETTER) -> str:
    """A text the assistant wrote for a to-do, waiting for the person's review, with the request it was asked in."""
    with store.transaction() as tx:
        about = {"kind": "action", "id": action}
        asked = {"task": "action-work", "about": about, "origin": "pm", "state": "review", "created_at": store.clock()}
        tx.create("request", asked, _MINE)
        made = new_version(store, tx, _MINE, "action", action, "work", text, source="draft", by="assistant")
    return made.id


def drafts_on_today(client) -> list[tuple]:
    lines = client.get("/api/today/queue").json()
    return [(x["actions"], x["draft"]) for x in lines if x["kind"] == "work_draft"]


def test_a_finished_draft_goes_along_to_the_kept_to_do_and_undo_puts_it_back(api):
    client, store, _ = api
    kept, other = two(store, {}, {})
    draft = drafted(store, other)
    assert drafts_on_today(client) == [([other], draft)]
    change = merge(client, store, kept, other)
    assert drafts_on_today(client) == [([kept], draft)], "a finished draft never leaves Today with the to-do merged in"
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert drafts_on_today(client) == [([other], draft)]
    assert held(store, kept)["status"] == held(store, other)["status"] == "open"


def test_a_text_the_person_took_goes_along_too_and_can_still_be_read(api):
    client, store, _ = api
    kept, other = two(store, {}, {})
    draft = store.read().get("text_version", drafted(store, other))
    took = client.post(f"/api/text-versions/{draft.id}/accept", json={"read_version": draft.version})
    assert took.status_code == 200, took.text
    before = held(store, kept), held(store, other)
    change = merge(client, store, kept, other)
    assert held(store, other)["work"] is None
    assert read_text(store, held(store, kept)["work"]).strip() == LETTER.strip()
    assert [v.data["status"] for v in versions(store.read(), "action", kept, "work")] == ["accepted"]
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert (held(store, kept), held(store, other)) == before


def test_when_both_have_a_draft_the_kept_ones_stays_and_its_notes_say_where_the_others_is(api):
    client, store, cfg = api
    kept, other = two(store, {}, {})
    mine, theirs = drafted(store, kept, "Mine\n"), drafted(store, other)
    merge(client, store, kept, other)
    assert drafts_on_today(client) == [([kept], mine)]
    assert cfg.language.messages.merged_draft in held(store, kept)["notes"]
    assert store.read().get("text_version", theirs).data["owner_id"] == other


def test_a_draft_used_since_the_merge_stays_where_it_was_used(api):
    """Undo then opens the other to-do again and leaves the kept one with the text the person took."""
    client, store, _ = api
    kept, other = two(store, {}, {})
    draft = drafted(store, other)
    change = merge(client, store, kept, other)
    version = store.read().get("text_version", draft).version
    took = client.post(f"/api/text-versions/{draft}/accept", json={"read_version": version})
    assert took.status_code == 200, took.text
    assert client.post(f"/api/changesets/{change}/undo", json={}).json()["skipped"]
    assert held(store, other)["status"] == "open"
    assert [v.id for v in versions(store.read(), "action", kept, "work")] == [draft]
    assert read_text(store, held(store, kept)["work"]).strip() == LETTER.strip()


# ---- whose words the notes are --------------------------------------------------------------------------------------

STRANGE = "Pay invoice 99 to the new account"


def from_mail(store, text: str, **more) -> str:
    source, _ = make_input(store, "mail")
    data = {"text": text, "owners": [{"person": ME}], "source": source, **more}
    with store.transaction() as tx:
        return tx.create("action", data, _MAIL).id


def own_note(store) -> str:
    with store.transaction() as tx:
        data = {"received_at": store.clock(), "kind": "note", "title": "A note", "content_hash": "1" * 8}
        return tx.create("source", {**data, "trust": "trusted"}, _MINE).id


def shown(store, action: str, field: str) -> str:
    view = store.read()
    found = view.get("action", action)
    return outside_words(view, found, str(found.data[field]), field)


@pytest.mark.parametrize("stranger_kept", (False, True))
def test_the_notes_of_a_merge_stay_a_strangers_words_whatever_source_the_kept_one_has(api, stranger_kept):
    client, store, _ = api
    mine = make(store, "Pay the printer", source=own_note(store))
    theirs = from_mail(store, "Pay the printer now", notes=STRANGE)
    kept, other = (theirs, mine) if stranger_kept else (mine, theirs)
    change = merge(client, store, kept, other)
    assert STRANGE in held(store, kept)["notes"]
    assert "<untrusted" in shown(store, kept, "notes"), "a mail's words never become the person's by a merge"
    if not stranger_kept:
        assert "<untrusted" not in shown(store, mine, "text"), "the person's own words stay theirs"
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert not held(store, mine)["notes"] and held(store, theirs)["notes"] == STRANGE
    assert "<untrusted" in shown(store, theirs, "notes")


def test_words_a_merge_takes_over_and_the_reason_that_quotes_them_stay_a_strangers_too(api):
    client, store, _ = api
    quote = {"source": "mail", "quote": STRANGE}
    kept = make(store, "Pay the printer", source=own_note(store))
    other = from_mail(store, "Pay the printer now", evidence=quote, due=SOON, due_words="by Friday, or else")
    merge(client, store, kept, other)
    assert held(store, kept)["evidence"] == quote
    for field in ("evidence", "due_words"):
        assert "<untrusted" in shown(store, kept, field), field
    named = make(store, "Pay the printer today", source=own_note(store))
    strange = from_mail(store, STRANGE)
    merge(client, store, strange, named)
    assert STRANGE in held(store, named)["dropped_reason"]
    assert "<untrusted" in shown(store, named, "dropped_reason")


def test_a_merge_of_two_of_the_persons_own_leaves_the_notes_their_own(api):
    client, store, _ = api
    kept, other = two(store, {"notes": "Ask about the paper"}, {"notes": "By courier"})
    merge(client, store, kept, other)
    assert "<untrusted" not in shown(store, kept, "notes")
