"""\"Wrong side?\" on an item the assistant filed by its own judgment (S-1275): the line says Reginald put it there, the
move is the person's own change with Undo (with the other items of its message or thread when asked), and one
describing lesson is recorded, active at once, shown in Handled for you with \"That's wrong\", and read by the next run
on mail from that sender. Names, ids and words come from the fixtures of `tests/test_sides.py`."""

from __future__ import annotations

import pytest

from engine import filing, sides
from engine.applier import undo
from engine.knowledge_section import stable_section
from engine.record_page import page
from engine.storage import WriteContext
from tests import test_sides as shared
from tests.test_filing_unsure import mail_item
from tests.test_sides import BUSINESS_ID, NOW, PERSONAL_ID

base, env = shared.base, shared.env
SENDER = "pat.marsh@example.com"
ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="test.wrong_side")


def _filed(env, sender=SENDER, key="m1", text="Pick up the order", side=BUSINESS_ID):
    """A to-do the assistant put on a side by its own judgment (no reason stamped), from a watched mail."""
    _, cfg, store = env
    item = mail_item(store, sender, key, text)
    record = store.read().get("action", item)
    with store.transaction() as tx:
        tx.update("action", item, {"project": side}, ASSISTANT, read_version=record.version)
    return item


def test_an_item_the_assistant_placed_on_its_own_says_so_and_lists_the_other_sides(env):
    _, cfg, store = env
    item = _filed(env)
    shown = page(store, "action", item, pm=None, cfg=cfg)["filed"]
    assert shown["by"] == "judgment" and shown["word"] is None
    assert shown["side_name"] == sides.side_names(store.read(), cfg)[BUSINESS_ID]
    assert [o["project"] for o in shown["move_options"]] == [PERSONAL_ID]
    # What the person made, and an item under no side, carry no such line.
    with store.transaction() as tx:
        mine = tx.create(
            "action", {"text": "Mine", "owners": [{"person": shared.ME}], "project": BUSINESS_ID}, shared._PM
        ).id
    assert page(store, "action", mine, pm=None, cfg=cfg)["filed"] is None


def test_wrong_side_moves_the_item_with_undo_and_records_one_active_lesson(env):
    _, cfg, store = env
    item = _filed(env)
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", item, now=NOW)
    view = store.read()
    assert done.count == 1 and view.get("action", item).data["project"] == PERSONAL_ID
    lesson = view.get("lesson", done.lesson)
    personal = sides.side_names(view, cfg)[PERSONAL_ID]
    assert lesson.data["status"] == "active" and lesson.data["activated"] == "correction"
    assert "Someone" in lesson.data["text"] and "@" not in lesson.data["text"]
    assert personal in lesson.data["text"]
    # One correction, one lesson: the signal names it, so no learning run is queued for it.
    signals = [s for s in view.list("signal") if s.data["kind"] == "edited"]
    assert len(signals) == 1 and signals[0].data["learned"] == [done.lesson]
    assert [r for r in view.list("request") if r.data["task"] == "learn-correction"] == []
    # Moved to Personal on purpose, so the grouped question about unsure items does not ask about it again.
    assert item not in {i.id for q in filing.questions(view, cfg, NOW) for i in q.items}
    undo(store, done.changeset)
    assert store.read().get("action", item).data["project"] == BUSINESS_ID


def test_the_lesson_is_read_by_the_next_run_on_mail_from_that_sender(env):
    _, cfg, store = env
    item = _filed(env)
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", item, now=NOW)
    text = store.read().get("lesson", done.lesson).data["text"]
    given = stable_section(store.read(), "notes", cfg.dispatch.knowledge)
    assert done.lesson in given.ids and text in given.text


def test_the_lesson_shows_in_learned_today_so_that_s_wrong_can_stop_it(env):
    _, cfg, store = env
    item = _filed(env)
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", item, now=NOW)
    entry = store.read().get("lesson", done.lesson)
    assert entry.data["activated"] and entry.data["kept_at"]  # what /knowledge/learned-today lists


def test_the_other_items_of_the_same_message_or_thread_move_along_only_when_asked(env):
    _, cfg, store = env
    one = _filed(env, key="m1", text="Pick up the order")
    two = _filed(env, key="m1", text="Pay the invoice")  # the same message
    other = _filed(env, sender="someone.else@example.com", key="m9", text="Unrelated")
    assert {i[1] for i in filing.siblings(store.read(), cfg, "action", one)} == {two}
    alone = filing.wrong_side(store, cfg, PERSONAL_ID, "action", one, now=NOW)
    assert alone.count == 1 and store.read().get("action", two).data["project"] == BUSINESS_ID
    undo(store, alone.changeset)
    both = filing.wrong_side(store, cfg, PERSONAL_ID, "action", one, with_message=True, now=NOW)
    view = store.read()
    assert both.count == 2
    assert [view.get("action", i).data["project"] for i in (one, two)] == [PERSONAL_ID, PERSONAL_ID]
    assert view.get("action", other).data["project"] == BUSINESS_ID
    undo(store, both.changeset)  # one Undo takes the whole step back
    assert {store.read().get("action", i).data["project"] for i in (one, two)} == {BUSINESS_ID}


def test_another_mail_with_the_same_sender_and_subject_is_not_the_same_message(env):
    """Newsletters, shops and automatic mail send every message under one subject; what makes a thread is in
    `tests/test_same_message.py`."""
    _, cfg, store = env
    one = _filed(env, key="m1")
    _filed(env, key="m2", text="Another one")  # mail_item gives every message the same subject and sender
    assert filing.siblings(store.read(), cfg, "action", one) == []


def test_it_fails_in_words_for_a_wrong_target_and_leaves_no_lesson_without_a_sender(env):
    _, cfg, store = env
    item = _filed(env)
    with pytest.raises(ValueError, match="isn't one of your sides"):
        filing.wrong_side(store, cfg, "PRJ-999", "action", item)
    with pytest.raises(ValueError, match="under that side already"):
        filing.wrong_side(store, cfg, BUSINESS_ID, "action", item)
    with pytest.raises(ValueError, match="there is no"):
        filing.wrong_side(store, cfg, PERSONAL_ID, "action", "ACT-9999")
    with store.transaction() as tx:
        bare = tx.create(
            "action", {"text": "From nowhere", "owners": [{"person": shared.ME}], "project": BUSINESS_ID}, ASSISTANT
        ).id
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", bare, now=NOW)
    assert done.lesson is None and store.read().get("action", bare).data["project"] == PERSONAL_ID
    assert store.read().list("lesson") == []  # the sender wasn't known: only the move


def test_the_lesson_describes_and_grants_no_power(env):
    from engine import learning_effects

    _, cfg, store = env
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", _filed(env), now=NOW)
    entry = store.read().get("lesson", done.lesson)
    assert not learning_effects.grants_power("lesson", entry.data)


def test_undoing_the_move_sets_its_lesson_aside_so_it_is_no_longer_followed(env):
    from engine.dispatcher import undo_changeset
    from engine.reversal import UNDONE_REASON

    _, cfg, store = env
    item = _filed(env)
    done = filing.wrong_side(store, cfg, PERSONAL_ID, "action", item, now=NOW)
    assert store.read().get("lesson", done.lesson).data["status"] == "active"
    undo_changeset(store, done.changeset)  # what the Undo button calls
    view = store.read()
    assert view.get("action", item).data["project"] == BUSINESS_ID
    lesson = view.get("lesson", done.lesson)
    assert (lesson.data["status"], lesson.data["discard_reason"]) == ("discarded", UNDONE_REASON)
