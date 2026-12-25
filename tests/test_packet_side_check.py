"""The last check of a packet (design 6.18): for every kind of work bound to a side, nothing that side hides is in what
the assistant reads, however closely the other sides' items are tied to the work: the same message, person, calendar
entry, series, or the item it follows. What a builder lets through is stopped before any AI account is called.

The items are the four sides of `tests/trust_fixture.py`, tied together; each kind of work is made by the flow that
makes it in the app."""

from __future__ import annotations

import pytest

from engine import packet as packets
from engine import provenance
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.corrections import request_change
from engine.dispatcher import process
from tests import trust_fixture as shared
from tests.test_draft_offer import go, read, runs
from tests.test_learning_sides import newest_learning
from tests.test_side_needed import asked, drafts, pick
from tests.test_trust_boundaries import KINDS, NOW, text_of
from tests.trust_fixture import TODAY, TOKENS, make, other_tokens

base, env, four = shared.base, shared.env, shared.four


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


@pytest.fixture
def tied(four):
    """The four sides with their items tied to the job's: the to-dos, questions, facts, notes, calendar entries, drafts
    and learned entries of every side name the job's person and share one message with it."""
    held = four.held
    person = held["job"].person
    shared_mail = make(
        four.store,
        "source",
        received_at="2026-10-19T09:00:00+00:00",
        kind="mail",
        title="one message for all of them",
        content_hash="m" * 64,
        trust="untrusted",
        sensitivity="internal",
        projects=[h.project for h in held.values()],
    )
    for side, token in TOKENS.items():
        project = held[side].project
        series = make(four.store, "series", title=f"{token} weekly call", project=project, repeats="weekly")
        entry = make(
            four.store,
            "event",
            title=f"{token} review",
            start="2026-10-26",
            project=project,
            people=[person],
            series=series,
            source=shared_mail,
            trust="trusted",
        )
        ties = {"source": shared_mail, "event": entry, "series": series}
        owners = [{"person": person}]
        make(four.store, "action", text=f"{token} tied to-do", owners=owners, project=project, **ties)
        make(four.store, "action", text=f"{token} done to-do", owners=owners, project=project, status="done", **ties)
        make(four.store, "question", to=person, title=f"{token} tied question", projects=[project], **ties)
        make(
            four.store,
            "question",
            to=person,
            title=f"{token} answered question",
            projects=[project],
            status="answered",
            answer=f"{token} answer",
            **ties,
        )
        make(four.store, "fact", text=f"{token} tied fact", project=project, trust="trusted", about=person, **ties)
        make(four.store, "note", text=f"{token} tied note", project=project, source=shared_mail, trust="trusted")
        make(
            four.store,
            "glossary_entry",
            term=f"{token} term",
            text=f"{token} term: what it means",
            meaning=f"what {token} means",
            status="active",
            kept_at=NOW.isoformat(),
            kept_by=four.me,
            origin="person",
            learned_at=NOW.isoformat(),
            applies_to={"scope": "projects", "projects": [project]},
        )
        make(
            four.store,
            "act",
            channel="copy",
            target={"kind": "message", "recipients": [{"person": person, "address": "robin@example.com"}]},
            parts={"subject": f"{token} draft", "body": f"{token} words"},
            status="draft",
            made_by="assistant",
            project=project,
            home_side=project,
            sources=[shared_mail],
        )
    return four


def side_draft(f, side: str) -> str:
    pick(f, asked(f), f.ids[side])
    (queued,) = drafts(f)
    return queued.id


def offer_draft(f, side: str) -> str:
    read(f)
    go(f)
    (queued,) = runs(f)
    return queued.id


def change_asked(f, side: str) -> str:
    request, _ = request_change(f.ws, f.store, f.cfg, "action", f.held[side].action, "Always say who it is for")
    return request


ALL = {**KINDS, "side-draft": side_draft, "offer-draft": offer_draft, "a change asked for": change_asked}


@pytest.mark.parametrize("name", list(ALL))
def test_no_kind_of_work_reads_what_its_side_hides_however_the_items_are_tied(tied, name):
    text = text_of(packets.build(tied.ws, tied.store, tied.cfg, ALL[name](tied, "job"), TODAY))
    assert TOKENS["job"] in text
    seen = [line for token in other_tokens("job") for line in text.splitlines() if token in line]
    assert not seen, seen[:6]


def test_learning_reads_nothing_its_side_hides_however_the_items_are_tied(tied):
    request_change(tied.ws, tied.store, tied.cfg, "action", tied.held["job"].action, "Always say who it is for")
    text = text_of(newest_learning(tied))
    seen = [line for token in other_tokens("job") for line in text.splitlines() if token in line]
    assert TOKENS["job"] in text and not seen, seen[:6]


def test_every_kind_of_work_bound_to_a_side_is_among_those_checked_here():
    assert provenance.BOUND_KINDS - {"learn-correction"} <= {n.removesuffix(" scoped to a side") for n in ALL}


def test_what_a_builder_lets_through_is_stopped_before_the_assistant_reads_it(four, monkeypatch):
    """A builder that forgets the side: the work stops with a reason in plain words and no AI account is called."""
    monkeypatch.setattr(packets, "_bound", lambda left_out: left_out)
    called = []
    set_responder(lambda task: called.append(task) or "{}")
    request = KINDS["notes"](four, "job")
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    stopped = four.store.read().get("request", request).data
    assert called == [] and stopped["state"] == "needs_you"
    assert stopped["waiting"] == packets.sides.word(four.cfg, "packet.another_side")


def test_a_message_that_only_mentions_another_sides_item_is_read(four):
    """Mail may hold an id and even an item's words; it is the message's own text, so the work goes on."""
    from engine.intake import hand_in

    words = f"{four.held['personal'].action}: {TOKENS['personal']} open action, see below."
    handed = hand_in(four.ws, four.store, pasted=words, project=four.held["job"].project, cfg=four.cfg)
    assert TOKENS["personal"] in text_of(packets.build(four.ws, four.store, four.cfg, handed.request, TODAY))
