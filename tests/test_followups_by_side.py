"""Follow-ups by person and per side, the waiting age from the first send, the next step in words, and a nudge that
says only what the record shows (design 7.5, 6.10; S-0946 B6a.1 to B6a.5, B6a.8).

A person with something on two sides has one section per side, each with its own message and counts, so a message never
joins what belongs to two sides. A chase moves the last word to the person and never the start of the wait.
A nudge cites "my note on" a day only when the record shows the person sent a note that day. Names and ids come
from the fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from api.app import create_app
from engine.followups import (
    CopyClaim,
    Held,
    mark_followed_up,
    mark_sent,
    put_on_hold,
    sections,
    sections_by_side,
    unmark_sent,
)
from engine.written_dates import day_words
from tests import test_promise_lines, test_sides
from tests.test_promise_lines import NOW as PROMISE_NOW
from tests.test_promise_lines import make as make_promise
from tests.test_promise_lines import me, other
from tests.test_sides import _PM, BOTH_PERSON, BUSINESS_ID, PERSONAL_ID

base, side_env = test_sides.base, test_sides.env
env = test_promise_lines.env

WHO = BOTH_PERSON["id"]
NOW = datetime(2026, 11, 18, 15, tzinfo=UTC)  # a working day


def ask(store, title: str, project: str) -> str:
    with store.transaction() as tx:
        return tx.create("question", {"to": WHO, "title": title, "projects": [project]}, _PM).id


def todo(store, text: str, project: str, *, owner: str = WHO) -> str:
    with store.transaction() as tx:
        return tx.create("action", {"text": text, "owners": [{"person": owner}], "project": project}, _PM).id


def two_sides(env):
    """WHO is asked one question on each side, and owes one to-do on each."""
    _, cfg, store = env
    ids = {
        "bq": ask(store, "Which trim size for the business title?", BUSINESS_ID),
        "pq": ask(store, "Which week suits the family dinner?", PERSONAL_ID),
        "ba": todo(store, "Send the business invoice", BUSINESS_ID),
        "pa": todo(store, "Book the family venue", PERSONAL_ID),
    }
    return cfg, store, ids


def mine(found, side):
    return next(s for s in found if s.person == WHO and s.side == side)


def test_a_person_with_items_on_two_sides_has_one_section_per_side_and_each_message_holds_only_its_own(side_env):
    cfg, store, ids = two_sides(side_env)
    found = [s for s in sections_by_side(store, cfg, NOW.date()) if s.person == WHO]
    assert {s.side for s in found} == {BUSINESS_ID, PERSONAL_ID}
    business, personal = mine(found, BUSINESS_ID), mine(found, PERSONAL_ID)
    assert business.side_name and personal.side_name and business.side_name != personal.side_name
    assert [q["id"] for q in business.questions] == [ids["bq"]] and [a["id"] for a in business.actions] == [ids["ba"]]
    assert [q["id"] for q in personal.questions] == [ids["pq"]] and [a["id"] for a in personal.actions] == [ids["pa"]]
    # Each message, count and age is made from that side's rows only.
    assert "business title" in business.message and "family" not in business.message
    assert "family dinner" in personal.message and "business" not in personal.message
    assert business.to_send == 2 and personal.to_send == 2
    # Across sides the person is still one section, as Today reads them.
    (whole,) = [s for s in sections(store, cfg, NOW.date()) if s.person == WHO]
    assert whole.side is None and len(whole.questions) == 2 and whole.to_send == 4


def test_a_row_on_no_side_sits_in_the_persons_section_for_no_side(side_env):
    _, cfg, store = side_env
    with store.transaction() as tx:
        tx.create("question", {"to": WHO, "title": "A loose question"}, _PM)
    found = [s for s in sections_by_side(store, cfg, NOW.date()) if s.person == WHO]
    loose = mine(found, None)
    assert loose.side_name is None and [q["title"] for q in loose.questions] == ["A loose question"]


def test_marking_one_sides_message_sent_marks_only_that_side_and_leaves_the_other_to_send(side_env):
    cfg, store, ids = two_sides(side_env)
    business = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    counts = mark_sent(store, cfg, WHO, sent_text=business.message, now=NOW, by_side=True, side=BUSINESS_ID)
    assert counts["question_ids"] == [ids["bq"]] and counts["action_ids"] == [ids["ba"]]
    view = store.read()
    assert view.get("question", ids["bq"]).data["status"] == "sent"
    assert view.get("question", ids["pq"]).data["status"] == "open"
    assert not view.get("action", ids["pa"]).data.get("told")
    personal = mine(sections_by_side(store, cfg, NOW.date()), PERSONAL_ID)
    assert personal.to_send == 2, "the other side is still to send"
    # Undo gives the one side back.
    unmark_sent(store, WHO, counts["question_ids"], counts["action_ids"])
    assert mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID).to_send == 2


def test_a_copy_of_one_sides_message_does_not_mark_the_other_sides_items(side_env):
    cfg, store, ids = two_sides(side_env)
    business = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    from engine.followups import copy_basis

    claim = CopyClaim(copied_text=business.message, basis=copy_basis(store.read(), business))
    held = Held(questions={ids["bq"]: store.read().get("question", ids["bq"]).version})
    counts = mark_sent(
        store, cfg, WHO, sent_text=business.message, now=NOW, held=held, copy=claim, by_side=True, side=BUSINESS_ID
    )
    assert counts["question_ids"] == [ids["bq"]]
    assert store.read().get("question", ids["pq"]).data["status"] == "open"


def test_each_sections_rows_name_the_person_and_where_and_the_section_names_the_side(side_env):
    cfg, store, _ = two_sides(side_env)
    found = sections_by_side(store, cfg, NOW.date())
    for side in (BUSINESS_ID, PERSONAL_ID):
        s = mine(found, side)
        assert s.name and s.side_name
        assert all(q["side"] == side for q in [*s.questions, *s.actions])


# ---- the waiting age from the first send ----


def test_after_a_chase_the_waiting_age_still_counts_from_the_first_send(side_env):
    cfg, store, ids = two_sides(side_env)
    rule = cfg.ui.followups
    first_day = NOW - timedelta(days=rule.question_after_days + 6)
    section = mine(sections_by_side(store, cfg, first_day.date()), BUSINESS_ID)
    mark_sent(store, cfg, WHO, sent_text=section.message, now=first_day, by_side=True, side=BUSINESS_ID)
    due = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    nudge = due.nudge
    assert nudge is not None
    mark_followed_up(
        store,
        cfg,
        WHO,
        nudge.question_ids,
        nudge.action_ids,
        sent_text=nudge.text,
        now=NOW,
        by_side=True,
        side=BUSINESS_ID,
    )
    after = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    waited = (NOW.date() - first_day.date()).days
    chased = [r for r in (*after.questions, *after.actions) if r["id"] in (*nudge.question_ids, *nudge.action_ids)]
    assert chased
    for row in (*after.questions, *after.actions):
        assert row["waiting_since"] == first_day.date().isoformat(), "a chase never moves the start of the wait"
        assert row["waiting_since_days"] == waited
    for row in chased:
        assert row["last_contact"] == NOW.date().isoformat() and row["last_contact_days"] == 0
    (q,) = after.questions
    assert q["waiting_days"] == 0, "the chase clock starts again"


def test_a_row_never_sent_has_no_start_and_no_last_contact(side_env):
    cfg, store, ids = two_sides(side_env)
    s = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    for row in (*s.questions, *s.actions):
        assert row["waiting_since"] is None and row["last_contact"] is None
        assert row["waiting_since_days"] is None and row["last_contact_days"] is None


def test_taking_a_mark_sent_back_starts_the_wait_over(side_env):
    cfg, store, ids = two_sides(side_env)
    business = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    counts = mark_sent(store, cfg, WHO, sent_text=business.message, now=NOW, by_side=True, side=BUSINESS_ID)
    unmark_sent(store, WHO, counts["question_ids"], counts["action_ids"])
    again = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    assert all(a["waiting_since"] is None for a in again.actions), "an undone telling leaves no waiting start"


# ---- the next step ----


def test_the_next_step_follows_the_follow_up_rule_for_a_question(side_env):
    cfg, store, ids = two_sides(side_env)
    rule = cfg.ui.followups
    sent_day = NOW - timedelta(days=1)
    section = mine(sections_by_side(store, cfg, sent_day.date()), BUSINESS_ID)
    assert section.questions[0]["next_step"] == "Send it to them."
    mark_sent(store, cfg, WHO, sent_text=section.message, now=sent_day, by_side=True, side=BUSINESS_ID)
    words = cfg.language.messages
    comes = sent_day.date() + timedelta(days=rule.question_after_days)
    before = mine(sections_by_side(store, cfg, comes - timedelta(days=1)), BUSINESS_ID)
    (q,) = before.questions
    assert not q["chase_due"]
    assert q["next_step"] == f"Follow up on {day_words(comes, words.date_format)}."
    on = mine(sections_by_side(store, cfg, comes), BUSINESS_ID)
    (q,) = on.questions
    assert q["chase_due"] and q["next_step"] == "Follow up now."


def test_the_next_step_for_a_to_do_with_no_date_uses_the_undated_rule(side_env):
    cfg, store, ids = two_sides(side_env)
    rule = cfg.ui.followups
    sent_day = NOW - timedelta(days=1)
    section = mine(sections_by_side(store, cfg, sent_day.date()), BUSINESS_ID)
    mark_sent(store, cfg, WHO, sent_text=section.message, now=sent_day, by_side=True, side=BUSINESS_ID)
    comes = sent_day.date() + timedelta(days=rule.undated_after_days)
    (a,) = mine(sections_by_side(store, cfg, comes - timedelta(days=1)), BUSINESS_ID).actions
    assert (
        not a["chase_due"] and a["next_step"] == f"Follow up on {day_words(comes, cfg.language.messages.date_format)}."
    )
    (a,) = mine(sections_by_side(store, cfg, comes), BUSINESS_ID).actions
    assert a["chase_due"] and a["next_step"] == "Follow up now."


# ---- the nudge says only what the record shows ----


def promise_nudge(env, *, said: bool | None = None, **more):
    """The nudge for a promise somebody made to the person (not yet told by the person), past its date."""
    _, cfg, store = env
    them = other(cfg)
    make_promise(
        store,
        [them],
        due=PROMISE_NOW.date() - timedelta(days=3),
        text="Send the interior proofs",
        promised_to=[me(cfg)],
        basis="said",
        **more,
    )
    found = next(s for s in sections(store, cfg, PROMISE_NOW.date()) if s.person == them)
    assert found.nudge is not None
    return cfg, found.nudge


def test_a_promise_made_to_the_person_is_never_followed_up_with_a_note_they_did_not_send(env):
    cfg, nudge = promise_nudge(env)
    assert "my note" not in nudge.text
    # Nothing says a day that isn't on the record: the promise names no source, so no day is said.
    words = cfg.language.messages
    assert nudge.text.splitlines()[2] == words.nudge_promise_intro_one_undated
    assert words.nudge_promise_ask_one in nudge.text
    assert PROMISE_NOW.strftime("%Y") not in nudge.text


def test_a_promise_with_a_source_day_says_the_day_it_was_said_or_received(env):
    _, cfg, store = env
    said = PROMISE_NOW - timedelta(days=9)
    with store.transaction() as tx:
        src = tx.create(
            "source",
            {
                "received_at": said.isoformat(),
                "sent_at": said.isoformat(),
                "kind": "watched:mailbox",
                "title": "Re: proofs",
                "content_hash": "0" * 64,
                "trust": "untrusted",
            },
            _PM,
        ).id
    cfg, nudge = promise_nudge(env, evidence={"source": src, "quote": "I will send them"}, source=src)
    words = cfg.language.messages
    assert nudge.text.splitlines()[2] == words.nudge_promise_intro_one.format(
        date=day_words(said.date(), words.date_format)
    )
    assert "my note" not in nudge.text


def test_a_to_do_the_person_told_someone_keeps_my_note_on_the_day_they_told_them(side_env):
    cfg, store, ids = two_sides(side_env)
    rule = cfg.ui.followups
    told = NOW - timedelta(days=rule.question_after_days + 2)
    section = mine(sections_by_side(store, cfg, told.date()), BUSINESS_ID)
    mark_sent(store, cfg, WHO, sent_text=section.message, now=told, by_side=True, side=BUSINESS_ID)
    nudge = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID).nudge
    assert nudge is not None
    words = cfg.language.messages
    assert words.nudge_intro.split("{")[0] in nudge.text or words.nudge_intro_one.split("{")[0] in nudge.text
    assert day_words(told.date(), words.date_format) in nudge.text


def test_a_second_nudge_names_the_day_of_the_first_send_not_the_day_of_the_chase(side_env):
    cfg, store, ids = two_sides(side_env)
    rule = cfg.ui.followups
    told = NOW - timedelta(days=2 * rule.question_after_days + 4)
    section = mine(sections_by_side(store, cfg, told.date()), BUSINESS_ID)
    mark_sent(store, cfg, WHO, sent_text=section.message, now=told, by_side=True, side=BUSINESS_ID)
    chase_day = told + timedelta(days=rule.question_after_days + 1)
    first = mine(sections_by_side(store, cfg, chase_day.date()), BUSINESS_ID).nudge
    mark_followed_up(
        store,
        cfg,
        WHO,
        first.question_ids,
        first.action_ids,
        sent_text=first.text,
        now=chase_day,
        by_side=True,
        side=BUSINESS_ID,
    )
    again = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID).nudge
    assert again is not None and again.round == 2
    words = cfg.language.messages
    assert day_words(told.date(), words.date_format) in again.text
    assert day_words(chase_day.date(), words.date_format) not in again.text


def test_a_list_that_mixes_a_note_and_a_promise_says_no_day(env):
    """One thing the person told them and one promise made to the person: no single day is true of both."""
    _, cfg, store = env
    them = other(cfg)
    make_promise(
        store,
        [them],
        due=PROMISE_NOW.date() - timedelta(days=3),
        text="Send the interior proofs",
        promised_to=[me(cfg)],
        basis="said",
    )
    told = make_promise(
        store,
        [them],
        due=PROMISE_NOW.date() - timedelta(days=3),
        text="Confirm the cover colors",
        told={them: (PROMISE_NOW.date() - timedelta(days=12)).isoformat()},
    )
    assert told
    found = next(s for s in sections(store, cfg, PROMISE_NOW.date()) if s.person == them)
    nudge = found.nudge
    assert nudge is not None and len(nudge.action_ids) == 2
    words = cfg.language.messages
    assert nudge.text.splitlines()[2] == words.nudge_promise_intro_undated.format(count=2)
    assert "my note" not in nudge.text


def sent_on(store, question: str, days_ago: int) -> None:
    now = store.read().get("question", question)
    sent = {"status": "sent", "sent_at": (NOW - timedelta(days=days_ago)).isoformat()}
    with store.transaction() as tx:
        tx.update("question", question, sent, _PM, read_version=now.version)


def test_a_follow_up_names_a_day_only_when_everything_in_it_went_out_that_day(side_env):
    """Two questions sent on two days: no day is true of both, so none is named. Sent on one day, that day is."""
    _, cfg, store = side_env
    wait = cfg.ui.followups.question_after_days
    first, second = ask(store, "Which trim size?", BUSINESS_ID), ask(store, "Which paper?", BUSINESS_ID)
    dates = cfg.language.messages.date_format
    days = [(NOW - timedelta(days=n)).date() for n in (wait + 1, wait + 9)]
    sent_on(store, first, wait + 1)
    sent_on(store, second, wait + 9)
    nudge = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID).nudge
    assert set(nudge.question_ids) == {first, second}
    assert not [d for d in days if day_words(d, dates) in nudge.text]
    sent_on(store, second, wait + 1)
    nudge = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID).nudge
    assert set(nudge.question_ids) == {first, second} and day_words(days[0], dates) in nudge.text


def test_holding_one_sides_message_holds_only_that_sides_questions(side_env):
    ws, cfg, store = side_env
    _, _, ids = two_sides(side_env)
    held = lambda q: store.read().get("question", q).data.get("held_for")  # noqa: E731
    flags = {"server.base_path": "/", "storage.backups.automatic": False}
    app = create_app(ws, ws.config(env={}, flags=flags), "t", ui_dist=ws.root / "no-ui")
    route = f"/api/followups/{WHO}/held-for"
    when = {"held_for": {"on": (datetime.now(UTC).date() + timedelta(days=4)).isoformat()}}
    with TestClient(app, headers={"Authorization": "Bearer t"}) as client:
        put = client.post(route, json={**when, "scope": {"side": BUSINESS_ID}})
        assert put.status_code == 200 and [h["id"] for h in put.json()["previous"]] == [ids["bq"]]
        assert held(ids["bq"]) and not held(ids["pq"])
        assert client.post(f"{route}/restore", json={"holds": put.json()["previous"]}).status_code == 200
        assert not held(ids["bq"])
        # With no side named it is the person's whole message, on every side, as it was before sides had their own.
        whole = client.post(route, json=when)
        assert {h["id"] for h in whole.json()["previous"]} == {ids["bq"], ids["pq"]}


def test_a_to_do_paused_after_the_copy_is_asked_about_and_can_still_be_marked_as_sent(side_env):
    """The person copied the note, paused one to-do in it, then pressed I've sent it: it did go, so it is asked about
    like anything that changed since the copy, never left out without a word."""
    cfg, store, ids = two_sides(side_env)
    section = mine(sections_by_side(store, cfg, NOW.date()), BUSINESS_ID)
    versions = {k: store.read().get(kind, ids[k]).version for k, kind in (("bq", "question"), ("ba", "action"))}
    copied = Held(questions={ids["bq"]: versions["bq"]}, actions={ids["ba"]: versions["ba"]}, message=section.message)
    put_on_hold(store, ids["ba"], "the new price list", now=NOW)
    to = {"now": NOW, "by_side": True, "side": BUSINESS_ID}
    counts = mark_sent(store, cfg, WHO, sent_text=section.message, held=copied, **to)
    assert counts["question_ids"] == [ids["bq"]] and [c["id"] for c in counts["changed"]] == [ids["ba"]]
    rest = Held(questions={}, actions={ids["ba"]: versions["ba"]}, message=section.message, as_copied=True)
    counts = mark_sent(store, cfg, WHO, sent_text=section.message, held=rest, **to)
    assert counts["action_ids"] == [ids["ba"]] and store.read().get("action", ids["ba"]).data["told"]
    assert store.read().get("action", ids["ba"]).data["on_hold"], "it stays paused"
