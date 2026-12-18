"""The opening trust batch of Phase 3: a search from a named side and routine learning for one unplaced source.

S-0914: a search for work on a named side finds that side's records, general guidance and guidance the person made
reach every side; never a record whose side isn't established yet. A search for work on no side still finds the
unplaced records, and a deliberate oversight request still finds every side's.

S-0915: routine learning for one unplaced source gets general lessons and that source's own, never another unplaced
source's, even when the two sources' mail is about the same subject.
"""

from __future__ import annotations

from datetime import UTC, datetime

from engine import provenance
from engine import search as workspace_search
from tests import trust_fixture as shared
from tests.trust_fixture import GENERAL_TOKEN, TOKENS, make

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
LOOSE_TOKEN = "LOOSE-ITEM-TOKEN"
STRAY_TOKEN = "STRAY-ITEM-TOKEN"
EVERY_SIDE_TOKEN = "EVERY-SIDE-TOKEN"
WORDS = "open action question lesson"


def _tokens(hits, *extra: str) -> set[str]:
    wanted = [*TOKENS.values(), GENERAL_TOKEN, *extra]
    return {token for token in wanted if any(token in hit.text for hit in hits)}


def _search(f, request_id: str):
    data = f.store.read().get("request", request_id).data
    sides = provenance.search_sides(f.store, f.cfg, data)
    query = workspace_search.Query(words=WORDS, kinds=("records", "knowledge", "facts"))
    return workspace_search.search(f.ws, f.store, query, limit=100, level="restricted", sides=sides)


def _request(f, **data) -> str:
    made = {"task": "ask", "note": "What is open?", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()}
    return make(f.store, "request", **{**made, **data})


def _unplaced_items(f) -> str:
    """An action under a project on no side, an action that names neither a project nor a source, and a lesson the
    person made reach every side. Returns the project on no side."""
    loose = make(f.store, "project", name="Loose top project")
    make(f.store, "action", text=f"{LOOSE_TOKEN} open action", owners=[{"person": f.me}], project=loose)
    make(f.store, "action", text=f"{STRAY_TOKEN} open action", owners=[{"person": f.me}])
    kept = datetime.now(UTC).isoformat()
    make(
        f.store, "lesson", text=f"{EVERY_SIDE_TOKEN} lesson from a message", status="active", origin="person",
        learned_at=kept, kept_at=kept, kept_by=f.me, every_side=True,
        evidence={"source": f.held["biza"].source, "quote": "a line"},
    )  # fmt: skip
    return loose


# ---- S-0914: a named side's search admits no record whose side isn't established ----------------------------------


def test_s0914_a_named_sides_search_finds_no_record_placed_on_no_side(four):
    _unplaced_items(four)
    found = _tokens(_search(four, _request(four, project=four.ids["job"])), LOOSE_TOKEN, STRAY_TOKEN)
    assert LOOSE_TOKEN not in found and STRAY_TOKEN not in found


def test_s0914_a_named_sides_search_keeps_its_own_records_general_guidance_and_guidance_for_every_side(four):
    _unplaced_items(four)
    found = _tokens(_search(four, _request(four, project=four.ids["job"])), EVERY_SIDE_TOKEN)
    assert found == {TOKENS["job"], GENERAL_TOKEN, EVERY_SIDE_TOKEN}


def test_s0914_a_search_for_work_on_no_side_still_finds_the_unplaced_records_and_no_sides(four):
    loose = _unplaced_items(four)
    found = _tokens(_search(four, _request(four, project=loose)), LOOSE_TOKEN, STRAY_TOKEN)
    assert {LOOSE_TOKEN, STRAY_TOKEN} <= found
    assert not found & set(TOKENS.values())


def test_s0914_a_deliberate_oversight_request_still_searches_everything(four):
    _unplaced_items(four)
    found = _tokens(_search(four, _request(four)), LOOSE_TOKEN, STRAY_TOKEN)
    assert found >= {*TOKENS.values(), LOOSE_TOKEN, STRAY_TOKEN}


def test_s0914_the_assistants_search_for_a_named_side_request_offers_no_unplaced_record(four):
    from engine import packet as packets

    _unplaced_items(four)
    req = four.store.read().get("request", _request(four, project=four.ids["job"]))
    hits = packets._PackSearch(four.ws, four.store, four.cfg, req)(WORDS, ("records", "knowledge"), (), 100)
    assert not _tokens(hits, LOOSE_TOKEN, STRAY_TOKEN) & {LOOSE_TOKEN, STRAY_TOKEN}


# ---- S-0915: routine learning tells one unplaced source from another -------------------------------------------------

MAILBOX_A, MAILBOX_B, JOB_MAILBOX, BIZ_MAILBOX = "first-inbox", "second-inbox", "job-inbox", "biz-inbox"
SENDER = "billing@shared-supplier.example.com"
SUBJECT = "Your statement is ready"


def _mailboxes(f) -> None:
    """Two mailboxes no side places, one serving the job and one serving a business."""
    from engine.config.schema import WatchSource

    f.cfg.watch.sources.append(WatchSource(id=MAILBOX_A, connector="mailbox", label="First inbox"))
    f.cfg.watch.sources.append(WatchSource(id=MAILBOX_B, connector="mailbox", label="Second inbox"))
    f.cfg.watch.sources.append(
        WatchSource(id=JOB_MAILBOX, connector="mailbox", label="Job inbox", sides=[f.ids["job"]])
    )
    f.cfg.watch.sources.append(
        WatchSource(id=BIZ_MAILBOX, connector="mailbox", label="Business inbox", sides=[f.ids["biza"]])
    )


def _corrected_in(f, mailbox: str, teaches: str) -> str:
    """The person sets a message from the same sender, with the same subject, aside in `mailbox`; the app proposes
    the sorting lesson that correction teaches, as it does on the set-aside route. Returns the lesson."""
    from engine import sorting_lessons

    snapshot = make(
        f.store, "snapshot", source=mailbox, key=f"<{mailbox}@example.com>", content_hash=mailbox.ljust(64, "0"),
        title=SUBJECT, seen_at=NOW.isoformat(), message={"sender": SENDER},
    )  # fmt: skip
    lesson = sorting_lessons.propose(f.ws, f.store, f.cfg, snapshot, teaches)
    assert lesson is not None
    _keep(f, lesson)
    return lesson


def _keep(f, lesson: str) -> None:
    """The person keeps the proposed lesson, as `POST /api/knowledge/{id}/keep` does with no scope of their own."""
    from engine import knowledge
    from engine.storage import WriteContext

    with f.store.transaction() as tx:
        found = tx.get("lesson", lesson)
        fields = knowledge.keep_fields(found, f.me, f.store.clock())
        fields.update(knowledge.keep_reach(tx, f.cfg, found, every_side=False, scope_given=False))
        tx.update(
            "lesson",
            lesson,
            fields,
            WriteContext(actor="pm", trust="trusted", op="test.keep"),
            read_version=found.version,
        )


def _sorting_lessons(f, mailbox: str) -> str:
    from engine import mail_sorting

    view = f.store.read()
    task, _ = mail_sorting.build_task(
        f.ws, f.cfg, [], view, provenance.sides_of_source(view, f.cfg, mailbox), source=mailbox
    )
    return task.stable


def _lesson_text(f, lesson: str) -> str:
    return f.store.read().get("lesson", lesson).data["text"]


def test_s0915_a_sorting_lesson_rests_on_the_mailbox_it_was_learned_from(four):
    _mailboxes(four)
    lesson = _corrected_in(four, MAILBOX_A, "sales")
    evidence = four.store.read().get("lesson", lesson).data.get("evidence") or {}
    assert evidence.get("watch") == MAILBOX_A


def test_s0915_two_unplaced_mailboxes_each_get_their_own_lesson_and_never_the_others(four):
    _mailboxes(four)
    a = _lesson_text(four, _corrected_in(four, MAILBOX_A, "sales"))
    b = _lesson_text(four, _corrected_in(four, MAILBOX_B, "work"))
    assert a != b
    first, second = _sorting_lessons(four, MAILBOX_A), _sorting_lessons(four, MAILBOX_B)
    assert a in first and b not in first
    assert b in second and a not in second
    assert GENERAL_TOKEN in first and GENERAL_TOKEN in second


def test_s0915_a_lesson_from_a_mailbox_on_a_side_never_teaches_another_sides_mailbox(four):
    _mailboxes(four)
    job = _lesson_text(four, _corrected_in(four, JOB_MAILBOX, "sales"))
    assert job in _sorting_lessons(four, JOB_MAILBOX)
    assert job not in _sorting_lessons(four, BIZ_MAILBOX)
    assert job not in _sorting_lessons(four, MAILBOX_A)


def _lesson_resting_on(f, source: str, token: str) -> None:
    """A lesson the assistant learned from mail in `source` and the person kept: learned, not written by them."""
    kept = datetime.now(UTC).isoformat()
    make(
        f.store, "lesson", text=f"{token} lesson from a message", status="active", origin="assistant",
        learned_at=kept, kept_at=kept, kept_by=f.me, evidence={"source": source, "quote": "a line"},
    )  # fmt: skip


def _saved_unplaced_source(f, title: str, mailbox: str | None = None) -> str:
    """A saved input on no side; with `mailbox`, read from that watched source."""
    watched = {"watched": {"source": mailbox, "key": f"<{title}>", "change": "new"}} if mailbox else {}
    return make(
        f.store, "source", received_at="2026-10-19T09:00:00+00:00", kind="mail", title=title,
        content_hash=title.replace(" ", "-").ljust(64, "0"), trust="untrusted", sensitivity="internal", **watched,
    )  # fmt: skip


def _notes_lessons(f, source: str) -> str:
    from engine.knowledge_section import lessons_for

    request = _request(f, source=source, task="notes", origin="input")
    scope, _ = provenance.scope_of(f.store, f.cfg, f.store.read().get("request", request).data, "notes")
    assert scope is not None and scope.unplaced
    return lessons_for(f.store.read(), "notes", scope.hides_knowledge)[0]


def test_s0915_a_packet_about_one_mailboxs_input_carries_no_lesson_learned_from_another_mailbox(four):
    _mailboxes(four)
    first = _saved_unplaced_source(four, "first inbox mail", MAILBOX_A)
    second = _saved_unplaced_source(four, "second inbox mail", MAILBOX_B)
    _lesson_resting_on(four, first, "FIRST-SOURCE-TOKEN")
    _lesson_resting_on(four, second, "SECOND-SOURCE-TOKEN")
    later = _saved_unplaced_source(four, "later first inbox mail", MAILBOX_A)
    text = _notes_lessons(four, later)
    assert "FIRST-SOURCE-TOKEN" in text and "SECOND-SOURCE-TOKEN" not in text


def test_s0915_a_lesson_learned_from_one_pasted_input_still_reaches_the_next(four):
    """Telling sources apart never stops learning: a correction on one pasted note reaches the next pasted note, so the
    assistant doesn't repeat a corrected mistake (the learning loop, design 6.22)."""
    first = _saved_unplaced_source(four, "first pasted notes")
    _lesson_resting_on(four, first, "PASTED-LESSON-TOKEN")
    later = _saved_unplaced_source(four, "next pasted notes")
    assert "PASTED-LESSON-TOKEN" in _notes_lessons(four, later)
