"""What an earlier version filed on a guess (design 6.32; the designer's answers F40 and F41): it stays under Personal,
or beside a side, one grouped question a day for each side offers moving it, Move is the person's own change with Undo,
Keep leaves it, and the same sender's items moved a second time add a rule, in use at once, that states its reach.
Nothing is filed on a guess any more (`tests/test_ask_first.py`). A note from mail needs no project. Names, ids and
words come from the fixtures of `tests/test_sides.py`."""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import filing, sides
from engine.applier import apply_as_person, undo
from engine.names import People
from engine.records import Scope
from engine.storage import WriteContext
from engine.unfiled import unfiled
from tests import test_sides as shared
from tests.conftest import DEMO_B
from tests.earlier_guesses import guessed_week
from tests.test_sides import (
    _PM,
    BUSINESS_ID,
    NOW,
    PERSONAL_ID,
    new_op,
)

# The workspace fixtures the sides tests build: each test here works on its own copy.
base, env = shared.base, shared.env


def personal_questions(view, cfg, now):
    """The questions about items waiting under Personal: the ones the rules filed beside a side are asked apart
    (`kept_under` names the side), and these tests are about Personal's."""
    return [q for q in filing.questions(view, cfg, now) if q.kept_under is None]


def sides_of(env, ops):
    _, cfg, store = env

    return sides.file_by_people(ops, store.read(), cfg, People(store, cfg), None)


def test_what_nothing_places_is_left_on_no_project_and_is_never_guessed(env):
    (got,) = sides_of(env, [new_op(text="Call about it")])
    assert got.project is None and got.filed_by is None


def test_without_a_personal_project_an_unplaced_item_stays_unfiled(env):
    ws, _, store = env
    cfg = shared.without(ws, "personal")

    (got,) = sides.file_by_people([new_op(text="Call about it")], store.read(), cfg, People(store, cfg), None)
    assert got.project is None


def test_what_a_first_read_filed_on_a_guess_is_one_question_and_nothing_is_unfiled(env):
    _, cfg, store = env
    projects = guessed_week(env)
    view = store.read()
    asked = personal_questions(view, cfg, NOW + timedelta(days=0))
    # one question, for the one other side, naming its items; the rest was placed by people or words
    assert len(asked) == 1 and asked[0].side == BUSINESS_ID
    unclear = {pid for mail_id, pid in projects.items() if pid == PERSONAL_ID}
    assert len(asked[0].items) >= 5 and unclear == {PERSONAL_ID}
    assert unfiled(view) == []  # no Unfiled row at all
    line = filing.summary(view, cfg, NOW)
    everyone = {(i.kind, i.id) for q in filing.questions(view, cfg, NOW) for i in q.items}
    assert line is not None and line.count == len(everyone) >= len(asked[0].items)


def test_move_is_the_persons_own_change_with_undo_and_the_step_is_one_correction(env):
    _, cfg, store = env
    guessed_week(env)
    first = personal_questions(store.read(), cfg, NOW)[0]
    items = [(i.kind, i.id, i.version) for i in first.items[:2]]
    done = filing.move(store, cfg, first.side, items, NOW)
    view = store.read()
    assert done.count == 2
    assert all(view.get(kind, rid).data["project"] == BUSINESS_ID for kind, rid, _ in items)
    edits = [
        s for s in view.list("signal") if s.data["kind"] == "edited" and set(s.data["refs"]) & {i[1] for i in items}
    ]
    # one step is one correction naming every item it moved, so it is one learning however many items move
    assert len(edits) == 1 and set(edits[0].data["refs"]) == {i[1] for i in items}
    # the person's own change: it is a changeset made as the person
    assert view.get("changeset", done.changeset) is not None
    undo(store, done.changeset)
    again = store.read()
    assert all(again.get(kind, rid).data["project"] == PERSONAL_ID for kind, rid, _ in items)


def test_a_move_of_some_items_keeps_the_rest_each_with_its_own_signal_and_one_undo_takes_all_of_it_back(env):
    _, cfg, store = env
    sender = "pat.marsh@example.com"
    ids = [mail_item(store, sender, f"m{n}", f"Item {n}") for n in range(5)]
    refs = [("action", i, None) for i in ids]
    done = filing.move(store, cfg, BUSINESS_ID, refs[:3], NOW, refs[3:])
    view = store.read()
    assert (done.count, done.kept) == (3, 2) and done.rule is None  # three items of one sender are one move
    assert [view.get("action", i).data["project"] for i in ids[:3]] == [BUSINESS_ID] * 3
    assert [view.get("action", i).data["project"] for i in ids[3:]] == [PERSONAL_ID] * 2
    noted = {s.data["kind"]: [] for s in view.list("signal")}
    for s in view.list("signal"):
        if s.data["kind"] in ("suggestion_chosen", "suggestion_dismissed"):
            noted[s.data["kind"]].append(s.data["refs"])
    assert sorted(noted["suggestion_chosen"]) == sorted([i] for i in ids[:3])  # a signal per item, moved or kept
    assert sorted(noted["suggestion_dismissed"]) == sorted([i] for i in ids[3:])
    # none of them is asked about again, today or later
    asked = {i.id for q in filing.questions(view, cfg, NOW + timedelta(days=3)) for i in q.items}
    assert not asked & set(ids)
    # one Undo puts the moved ones back and takes the keeps back with it: all five are asked about again
    undo(store, done.changeset)
    back = store.read()
    assert [back.get("action", i).data["project"] for i in ids] == [PERSONAL_ID] * 5
    asked = {i.id for q in filing.questions(back, cfg, NOW + timedelta(days=3)) for i in q.items}
    assert set(ids) <= asked


def test_a_side_is_asked_once_a_day(env):
    _, cfg, store = env
    guessed_week(env)
    first = personal_questions(store.read(), cfg, NOW)[0]
    filing.move(store, cfg, first.side, [(i.kind, i.id, i.version) for i in first.items[:1]], NOW)
    assert personal_questions(store.read(), cfg, NOW) == []  # answered today: the rest wait
    assert personal_questions(store.read(), cfg, NOW + timedelta(days=1))  # and come back tomorrow


def test_keep_leaves_the_items_under_personal_and_they_are_never_asked_again(env):
    _, cfg, store = env
    guessed_week(env)
    first = personal_questions(store.read(), cfg, NOW)[0]
    kept = [(i.kind, i.id, i.version) for i in first.items]
    filing.keep(store, cfg, first.side, kept, NOW)
    view = store.read()
    assert all(view.get(kind, rid).data["project"] == PERSONAL_ID for kind, rid, _ in kept)
    assert personal_questions(view, cfg, NOW + timedelta(days=3)) == []


@pytest.mark.parametrize("kind", ["action", "question"])
def test_what_the_person_filed_under_personal_by_hand_is_never_asked_about(env, kind):
    _, cfg, store = env
    who = store.read().list("person")[0].id
    fields = {
        "action": {"text": "Pay the yearly fee", "owners": [{"person": who}], "status": "open"},
        "question": {"title": "Is the yearly fee paid?", "to": who, "status": "open"},
    }[kind]
    with store.transaction() as tx:
        item = tx.create(kind, fields, WriteContext(actor="assistant", trust="untrusted", op="test.file"))

    def asked():
        view = store.read()
        return item.id in {i.id for i in filing.waiting(view, cfg)}

    def file(side):
        view = store.read()
        value = [side] if kind == "question" else side
        field = "projects" if kind == "question" else "project"
        op = {"op": "record.edit", "record": {"kind": kind, "id": item.id}, "fields": {field: value}}
        return apply_as_person(store, cfg, [op | {"read_version": view.get(kind, item.id).version}], "Filed")

    file(PERSONAL_ID)
    assert not asked()
    # Moved away and brought back by Undo, it is still where the person put it.
    undo(store, file(BUSINESS_ID))
    assert not asked()


def test_a_guess_moved_away_and_brought_back_by_undo_is_asked_about_again(env):
    _, cfg, store = env
    guessed_week(env)
    first = personal_questions(store.read(), cfg, NOW)[0].items[0]
    done = filing.move(store, cfg, BUSINESS_ID, [(first.kind, first.id, first.version)], NOW)
    undo(store, done.changeset)
    assert first.id in {i.id for i in filing.waiting(store.read(), cfg)}


def test_a_move_is_refused_for_an_item_no_longer_under_personal(env):
    _, cfg, store = env
    guessed_week(env)
    first = personal_questions(store.read(), cfg, NOW)[0]
    item = first.items[0]
    filing.move(store, cfg, first.side, [(item.kind, item.id, item.version)], NOW)
    with pytest.raises(ValueError, match="meanwhile"):
        filing.move(store, cfg, first.side, [(item.kind, item.id, None)], NOW)
    with pytest.raises(ValueError, match="isn't one of your sides"):
        filing.move(store, cfg, "PRJ-999", [(item.kind, item.id, None)], NOW)


def mail_item(store, sender: str, key: str, text: str) -> str:
    """A to-do under Personal from a watched mail by a sender, the way a read of a mailbox leaves one."""
    with store.transaction() as tx:
        tx.create(
            "snapshot",
            {
                "source": "box",
                "key": key,
                "title": "Subject",
                "content_hash": key,
                "seen_at": NOW.isoformat(),
                "message": {"sender": f"Someone <{sender}>"},
            },
            _PM,
        )
        source = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mail",
                "title": "Subject",
                "content_hash": key,
                "trust": "untrusted",
                "watched": {"source": "box", "key": key, "change": "new"},
            },
            _PM,
        )
    with store.transaction() as tx:
        # made by the assistant: the engine's own context
        from engine.storage import WriteContext

        made = tx.create(
            "action",
            {"text": text, "owners": [{"person": shared.ME}], "project": PERSONAL_ID, "source": source.id},
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        )
    return made.id


def test_moving_the_same_sender_a_second_time_adds_a_rule_in_use_at_once_and_one_undo_takes_it_back(env):
    _, cfg, store = env
    sender = "pat.marsh@example.com"
    first = mail_item(store, sender, "m1", "Send the venue list")
    second = mail_item(store, sender, "m2", "Send the headcount")
    one = filing.move(store, cfg, BUSINESS_ID, [("action", first, None)], NOW)
    assert one.rule is None and store.read().list("rule") == []
    two = filing.move(store, cfg, BUSINESS_ID, [("action", second, None)], NOW + timedelta(hours=1))
    assert two.rule is not None
    rule = store.read().get("rule", two.rule)
    name = sides.side_list(store.read(), cfg)[0].name
    assert rule.data["status"] == "active" and rule.data["kept_by"] == People(store, cfg).pm  # nothing waits for a Keep
    assert rule.data["evidence"]["quote"]  # it says why it is there
    assert sender in rule.data["text"] and name in rule.data["text"]  # it states its reach
    assert Scope.model_validate(rule.data["applies_to"]).scope == "workspace"
    undo(store, two.changeset)
    assert store.read().get("rule", two.rule) is None
    assert store.read().get("action", second).data["project"] == PERSONAL_ID


def test_a_filing_rule_the_person_took_out_is_not_added_again(env):
    from engine.applier import apply_as_person

    _, cfg, store = env
    ids = [mail_item(store, "pat.marsh@example.com", f"m{n}", f"Item {n}") for n in range(3)]
    filing.move(store, cfg, BUSINESS_ID, [("action", ids[0], None)], NOW)
    rule = filing.move(store, cfg, BUSINESS_ID, [("action", ids[1], None)], NOW).rule
    apply_as_person(store, cfg, [{"op": "rule.retire", "id": rule}], "Stopped it")
    assert filing.move(store, cfg, BUSINESS_ID, [("action", ids[2], None)], NOW).rule is None


def test_a_move_that_was_undone_does_not_count_toward_the_rule(env):
    _, cfg, store = env
    sender = "pat.marsh@example.com"
    ids = [mail_item(store, sender, f"m{n}", f"Item {n}") for n in range(3)]
    one = filing.move(store, cfg, BUSINESS_ID, [("action", ids[0], None)], NOW)
    undo(store, one.changeset)
    two = filing.move(store, cfg, BUSINESS_ID, [("action", ids[1], None)], NOW + timedelta(hours=1))
    assert two.rule is None  # one move counts, the undone one does not
    three = filing.move(store, cfg, BUSINESS_ID, [("action", ids[2], None)], NOW + timedelta(hours=2))
    assert three.rule is not None


def test_a_rule_is_not_added_twice(env):
    _, cfg, store = env
    ids = [mail_item(store, "pat.marsh@example.com", f"m{n}", f"Item {n}") for n in range(3)]
    filing.move(store, cfg, BUSINESS_ID, [("action", ids[0], None)], NOW)
    assert filing.move(store, cfg, BUSINESS_ID, [("action", ids[1], None)], NOW).rule is not None
    assert filing.move(store, cfg, BUSINESS_ID, [("action", ids[2], None)], NOW).rule is None
    assert len(store.read().list("rule")) == 1


def test_a_note_from_mail_needs_no_project_and_takes_its_mails_side(env):
    _, cfg, store = env
    from engine.storage import WriteContext

    ids = {}
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mail",
                "title": "Subject",
                "content_hash": "h",
                "trust": "untrusted",
                "watched": {"source": "box", "key": "k", "change": "new"},
            },
            _PM,
        )
        ctx = WriteContext(actor="assistant", trust="untrusted", op="test.filing")
        ids["note"] = tx.create("note", {"text": "Thanks for the update.", "source": source.id}, ctx).id
        ids["loose"] = tx.create("note", {"text": "A note nobody filed."}, ctx).id
    rows = {i.id for i in unfiled(store.read())}
    assert ids["note"] not in rows and ids["loose"] in rows  # a mail's note is never filing work
    # and when its to-do moves, the note moves with it (it takes its mail's side)
    with store.transaction() as tx:
        action = tx.create(
            "action",
            {"text": "Reply", "owners": [{"person": shared.ME}], "project": PERSONAL_ID, "source": source.id},
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        )
        note = tx.get("note", ids["note"])
        tx.update("note", note.id, {"project": PERSONAL_ID}, _PM, read_version=note.version)
    # it is never itself in the question: only the to-do is asked about
    assert [(i.kind, i.id) for i in filing.waiting(store.read(), cfg)] == [("action", action.id)]
    filing.move(store, cfg, BUSINESS_ID, [("action", action.id, None)], NOW)
    assert store.read().get("note", ids["note"]).data["project"] == BUSINESS_ID


def test_a_question_waits_under_personal_by_its_list_and_moves_by_it(env):
    _, cfg, store = env
    from engine.storage import WriteContext

    with store.transaction() as tx:
        asked = tx.create(
            "question",
            {"to": shared.ME, "title": "Which one?", "projects": [PERSONAL_ID]},
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        ).id
    assert [(i.kind, i.id) for i in filing.waiting(store.read(), cfg)] == [("question", asked)]
    filing.move(store, cfg, BUSINESS_ID, [("question", asked, None)], NOW)
    assert store.read().get("question", asked).data["projects"] == [BUSINESS_ID]


def test_a_source_serving_two_sides_offers_only_those_sides(env):
    ws, cfg, store = env
    from tests.test_many_sides import THIRD_NAME, a_watched_source, add_side, serve

    second = add_side(env, shared.OTHER_BUSINESS_NAME)
    add_side(env, THIRD_NAME)
    source = a_watched_source(env, serve(env, BUSINESS_ID, second))
    from engine.storage import WriteContext

    with store.transaction() as tx:
        tx.create(
            "action",
            {"text": "Look into it", "owners": [{"person": shared.ME}], "project": PERSONAL_ID, "source": source},
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        )
    (waiting,) = filing.waiting(store.read(), cfg)
    assert set(waiting.could_be) == {BUSINESS_ID, second}  # the third side isn't served, so it isn't offered
    (asked,) = personal_questions(store.read(), cfg, NOW)  # one question, with a choice of the two sides it could be
    assert {c.project for c in asked.sides} == {BUSINESS_ID, second}
    assert filing.summary(store.read(), cfg, NOW).subject is None  # two sides to pick from: the line names none


def test_a_job_and_a_business_beside_personal_get_one_question_with_a_choice_and_one_line_naming_neither(env):
    """Two sides beside Personal (design 6.32, check U15): what no signal places could be either side's, so every item
    is in one question that lets the person pick the side, asked at most once a day while a side is unanswered, and
    Today says it in one line that names no single side while there are two."""
    import json

    from engine import today_queue
    from tests.test_many_sides import add_side

    ws, cfg, store = env
    job = add_side(env, "Weekday job", kind="job")
    guessed_week(env)
    view = store.read()
    (asked,) = personal_questions(view, cfg, NOW)  # one question, not one for each side
    assert [c.project for c in asked.sides] == [BUSINESS_ID, job]  # a choice of the sides, in the person's order
    assert asked.side == BUSINESS_ID  # it starts on the first
    both = {(i.kind, i.id) for i in asked.items}
    assert both and len(both) == len(asked.items) and unfiled(view) == []  # each item once
    # Today: one line for the question, counting each item once, naming neither side.
    shown = [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "unfiled" and x.state == "which_side"]
    everyone = {(i.kind, i.id) for q in filing.questions(view, cfg, NOW) for i in q.items}
    assert len(shown) == 1 and shown[0].subject is None and shown[0].count == len(everyone) > len(both)
    # The items sit under Personal and beside a side, so the line is on no one side (every side's tab shows it).
    assert shown[0].side is None
    sheet = json.loads((DEMO_B.parents[2] / "web" / "src" / "wording" / "en.json").read_text(encoding="utf-8"))
    assert "{business}" not in sheet["queue.sides.many.other"] and "{business}" not in sheet["queue.sides.meta.many"]
    # Moving one item to the business answers the business for today; the job is still unanswered, so the rest are asked
    # again, once, and tomorrow all of them are.
    first = asked.items[0]
    filing.move(store, cfg, BUSINESS_ID, [(first.kind, first.id, first.version)], NOW)
    (after,) = personal_questions(store.read(), cfg, NOW)
    assert len(after.items) == len(both) - 1
    filing.keep(store, cfg, job, [(i.kind, i.id, i.version) for i in after.items], NOW)
    assert personal_questions(store.read(), cfg, NOW) == []  # every side answered today, and the rest are kept


def test_an_item_of_a_source_serving_one_side_is_asked_about_only_for_that_side(env):
    """Beside a job, an item that waits under Personal and came from a source serving only the business is offered to
    the business alone: no choice, and the job is never named."""
    from engine.storage import WriteContext
    from tests.test_many_sides import a_watched_source, add_side, serve

    ws, cfg, store = env
    job = add_side(env, "Weekday job", kind="job")
    source = a_watched_source(env, serve(env, BUSINESS_ID))
    with store.transaction() as tx:
        tx.create(
            "action",
            {"text": "Look into it", "owners": [{"person": shared.ME}], "project": PERSONAL_ID, "source": source},
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        )
    (asked,) = [q for q in personal_questions(store.read(), cfg, NOW) if q.items[0].text == "Look into it"]
    assert [c.project for c in asked.sides] == [BUSINESS_ID] and job not in {c.project for c in asked.sides}


# ---- items the rules filed beside a side on a guess (P110 J10 leftover) ----------------------------------------------


def guessed_beside(store):
    """The actions the rules filed under the business on a guess: no project from the assistant, an unsure reason."""
    return [
        a
        for a in store.read().list("action")
        if (a.data.get("filed_by") or {}).get("unsure") and a.data.get("project") == BUSINESS_ID
    ]


def beside_questions(view, cfg, now):
    return [q for q in filing.questions(view, cfg, now) if q.kept_under is not None]


def test_what_the_rules_filed_beside_a_side_on_a_guess_is_asked_about_grouped_by_that_side(env):
    _, cfg, store = env
    guessed_week(env)
    guessed = {a.id for a in guessed_beside(store)}
    assert len(guessed) == 4
    (asked,) = beside_questions(store.read(), cfg, NOW)  # one question: they all sit on the business
    assert asked.kept_under == filing.Choice(BUSINESS_ID, asked.kept_under.name)
    assert {i.id for i in asked.items} == guessed
    assert [c.project for c in asked.sides] == [PERSONAL_ID]  # they could be Personal's, the only other place
    assert all(i.filed_to == BUSINESS_ID for i in asked.items)
    # An item the assistant filed itself (no reason kept) and Personal's own are not in it.
    assert guessed.isdisjoint({i.id for q in personal_questions(store.read(), cfg, NOW) for i in q.items})


def test_with_a_job_beside_the_business_the_question_offers_personal_and_the_other_side(env):
    from tests.test_many_sides import add_side

    _, cfg, store = env
    job = add_side(env, "Weekday job", kind="job")
    guessed_week(env)
    (asked,) = beside_questions(store.read(), cfg, NOW)
    assert asked.kept_under.project == BUSINESS_ID
    assert [c.project for c in asked.sides] == [PERSONAL_ID, job]  # Personal first, then the other side, never its own


def test_moving_a_guess_to_personal_is_the_persons_own_change_clears_the_rules_reason_and_undo_restores_it(env):
    _, cfg, store = env
    guessed_week(env)
    (asked,) = beside_questions(store.read(), cfg, NOW)
    first = asked.items[0]
    done = filing.move(store, cfg, PERSONAL_ID, [(first.kind, first.id, first.version)], NOW)
    moved = store.read().get(first.kind, first.id).data
    assert (moved["project"], moved["filed_by"]) == (PERSONAL_ID, None)
    assert first.id not in {i.id for q in filing.questions(store.read(), cfg, NOW + timedelta(days=1)) for i in q.items}
    edits = [s for s in store.read().list("signal") if s.data["kind"] == "edited" and first.id in s.data["refs"]]
    assert len(edits) == 1  # a correction like any other move
    undo(store, done.changeset)
    back = store.read().get(first.kind, first.id).data
    assert back["project"] == BUSINESS_ID and back["filed_by"]["unsure"] is True
    with pytest.raises(ValueError, match="already"):
        filing.move(store, cfg, BUSINESS_ID, [(first.kind, first.id, None)], NOW)


def test_keep_leaves_a_guess_where_it_is_and_it_is_never_asked_again(env):
    _, cfg, store = env
    guessed_week(env)
    (asked,) = beside_questions(store.read(), cfg, NOW)
    kept = [(i.kind, i.id, i.version) for i in asked.items]
    filing.keep(store, cfg, PERSONAL_ID, kept, NOW)
    view = store.read()
    assert all(view.get(kind, rid).data["project"] == BUSINESS_ID for kind, rid, _ in kept)
    assert beside_questions(view, cfg, NOW + timedelta(days=3)) == []


def test_a_guess_the_person_moved_by_hand_or_the_assistant_filed_itself_is_not_asked_about(env):
    _, cfg, store = env
    guessed_week(env)
    (asked,) = beside_questions(store.read(), cfg, NOW)
    edited = asked.items[0]
    with store.transaction() as tx:
        current = tx.get(edited.kind, edited.id)
        tx.update(edited.kind, edited.id, {"project": PERSONAL_ID}, _PM, read_version=current.version)
    again = {i.id for q in beside_questions(store.read(), cfg, NOW) for i in q.items}
    assert edited.id not in again and len(again) == 3
    # The six the assistant filed under the business itself carry no reason, so they are never in a question.
    own = [
        a for a in store.read().list("action") if a.data.get("project") == BUSINESS_ID and not a.data.get("filed_by")
    ]
    assert len(own) == 6 and {a.id for a in own}.isdisjoint(again)


def test_a_move_is_refused_for_an_item_that_is_neither_under_personal_nor_a_guess(env):
    _, cfg, store = env
    guessed_week(env)
    own = next(
        a for a in store.read().list("action") if a.data.get("project") == BUSINESS_ID and not a.data.get("filed_by")
    )
    with pytest.raises(ValueError, match="meanwhile"):
        filing.move(store, cfg, PERSONAL_ID, [("action", own.id, None)], NOW)


def test_the_line_names_no_single_side_when_the_items_sit_on_several_and_the_one_it_sits_on_when_they_share_one(env):
    _, cfg, store = env
    guessed_week(env)
    both = filing.summary(store.read(), cfg, NOW)
    assert both.side is None  # under Personal and under the business
    (asked,) = beside_questions(store.read(), cfg, NOW)
    filing.keep(store, cfg, PERSONAL_ID, [(i.kind, i.id, i.version) for i in asked.items], NOW)
    for q in personal_questions(store.read(), cfg, NOW):
        filing.keep(store, cfg, q.side, [(i.kind, i.id, i.version) for i in q.items], NOW)
    assert filing.summary(store.read(), cfg, NOW + timedelta(days=2)) is None


def test_the_which_side_question_waits_while_the_first_reading_of_older_mail_is_under_way(env):
    """S-1258: what looks unsure while older mail is still being read often files itself, so the question is asked once
    the
    reading is done, never while it runs."""
    from engine import today_queue
    from engine.storage import WriteContext

    ws, cfg, store = env
    guessed_week(env)

    def asked():
        return [x for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "unfiled" and x.state == "which_side"]

    assert len(asked()) == 1
    with store.transaction() as tx:
        running = tx.create(
            "request",
            {
                "state": "running",
                "intake": "inbox",
                "task": "extract",
                "origin": "input",
                "created_at": NOW.isoformat(),
            },
            WriteContext(actor="assistant", trust="untrusted", op="test.filing"),
        ).id
    assert asked() == [], "the reading is under way"
    with store.transaction() as tx:
        cur = tx.get("request", running)
        tx.update("request", running, {"state": "done"}, _PM, read_version=cur.version)
    assert len(asked()) == 1, "asked again once the reading is done"


@pytest.mark.parametrize(
    "cause",
    [
        {"kind": "paused", "account": "main", "until": (NOW + timedelta(days=5)).isoformat()},
        {"kind": "offline", "since": NOW.isoformat(), "until": NOW.isoformat()},
        {"kind": "budget", "period": "month", "until": (NOW + timedelta(days=9)).isoformat()},
    ],
    ids=lambda cause: cause["kind"],
)
def test_the_which_side_question_never_waits_for_reading_that_is_held_up(env, cause):
    """S-2271: an account that waits for its limit can hold the rest of the older mail for days."""
    from engine import today_queue

    ws, cfg, store = env
    guessed_week(env)
    older_mail(store, state="queued", cause=cause)
    assert [x.state for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "unfiled"] == ["which_side"]


@pytest.mark.parametrize("state", ["queued", "running"])
def test_a_question_about_a_person_stays_while_older_mail_is_read(env, state):
    """S-2271: a question once shown stays until it is answered; a second mailbox being read takes none away."""
    from engine import today_queue
    from tests.test_ask_first import mail, read

    ws, cfg, store = env
    read(env, mail("The spring booking"), mail("The stand", "Pim Sorrel <pim@quarryfold.example.com>"))

    def asked():
        return [x.key for x in today_queue.queue(ws, store, cfg, NOW) if x.kind == "whose"]

    before = asked()
    assert len(before) == 2
    older_mail(store, state=state)
    assert asked() == before


def older_mail(store, **said) -> str:
    """One message of a mailbox's older mail that the assistant hasn't read to the end."""
    from engine.storage import WriteContext

    data = {"intake": "inbox", "task": "extract", "origin": "input", "created_at": NOW.isoformat(), **said}
    with store.transaction() as tx:
        return tx.create("request", data, WriteContext(actor="assistant", trust="untrusted", op="test.filing")).id
