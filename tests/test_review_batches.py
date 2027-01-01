"""What the assistant did, as batches (design 7.7, 6.32): one batch for what one read took in, holding only what is
worth a look; nothing in it waits for an approval, and it is a line of Today only while something in it was refused;
folded when left unopened, and no action on Today ever adds a line to Today. Names and ids come from the fixtures; the
AI is the stub."""

from __future__ import annotations

from datetime import timedelta

import pytest

from api import review_lines
from engine import add_todo, review_batches, source_intake
from engine.applier import apply_as_person
from engine.packet import note_blocks
from tests.test_source_intake import NOW, every_line, item, lines_of, mail, make, read, requests_of
from tests.test_source_intake import with_changeset as _with_changeset


@pytest.fixture
def env(tmp_path):
    ws, cfg, store = make(tmp_path, [mail("new", 2), mail("mid", 3), mail("old", 4), item("page")])
    yield ws, cfg, store
    store.close()


def batch(env):
    """The source's intake, read: one request for each item."""
    read(env)
    return requests_of(env[2], intake="m")


def with_changeset(store, request_id, ops):
    """The changeset the assistant would have made, its ops grouped as the applier groups them."""
    cs_id = _with_changeset(store, request_id, ops)
    found = store.read().get("changeset", cs_id)
    with store.transaction() as tx:
        tx.update(
            "changeset",
            cs_id,
            {"ops": [{**o, "group": f"g{o['index']}"} for o in found.data["ops"]]},
            review_batches._PM,
            read_version=found.version,
        )
    return cs_id


def finish(store, requests):
    """The requests that have nothing to show: done, so the batch is ready."""
    for r in requests:
        with store.transaction() as tx:
            cur = tx.get("request", r.id)
            tx.update("request", r.id, {"state": "done"}, review_batches._PM, read_version=cur.version)


def test_facts_sources_and_notes_are_filed_quietly_so_a_batch_of_them_has_no_line(env):
    ws, cfg, store = env
    requests = batch(env)
    for r in requests:
        with_changeset(store, r.id, [("fact", "applied"), ("note", "applied"), ("event.add", "applied")])
    assert lines_of(env, "review", "intake_review", "batches") == []
    # What changed says it was filed, not that it waits for a look.
    for r in requests:
        cs = store.read().get("changeset", store.read().get("request", r.id).data["changeset"])
        assert review_batches.review_of(cs.data) == "filed"


def test_an_item_carries_the_exact_words_it_rests_on_and_the_input_they_are_in(env):
    """A review item can open its evidence in place: the quote the op cites, and the input it was read from; an op that
    cites nothing carries neither."""
    ws, cfg, store = env
    first, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("action.add", "applied"), ("action.add", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [dict(o) for o in found.data["ops"]]
    ops[0]["op"] = {**ops[0]["op"], "evidence": {"quote": "send the spine options by Friday"}}
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    cited, plain = line.items
    source = store.read().get("request", first.id).data["source"]
    assert (cited.quote, cited.evidence_source) == ("send the spine options by Friday", source)
    assert (plain.quote, plain.evidence_source) == (None, None)


def test_only_what_needs_a_look_is_counted_and_listed_in_the_batch(env):
    ws, cfg, store = env
    first, second, third, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied"), ("fact", "applied"), ("note", "applied")])
    with_changeset(store, second.id, [("fact", "applied"), ("text.draft", "applied"), ("question.add", "applied")])
    with_changeset(store, third.id, [("note", "applied")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert line.count == 2, "the request that filed only a note has nothing to look at"
    assert line.outcome == {"actions_added": 1, "drafts": 1, "questions": 1}
    assert [(i.kind, i.what) for i in line.items] == [
        ("batch_item", "action"),
        ("batch_item", "draft"),
        ("batch_item", "question"),
    ]
    assert line.changesets == [], "nothing was refused, so there is nothing to dismiss"


def test_a_request_handed_in_alone_is_one_batch_of_what_needs_a_look(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        plain = tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id
    with_changeset(store, plain, [("fact", "applied"), ("action.add", "applied"), ("action.add", "applied")])
    (line,) = lines_of(env, "review")
    assert (line.count, [i.what for i in line.items]) == (2, ["action", "action"])
    assert line.changesets == []


def test_once_shown_a_batch_is_looked_at_with_no_signal_and_nothing_waits_for_an_approval(env):
    ws, cfg, store = env
    first, second, third, *rest = batch(env)
    made = [
        with_changeset(store, first.id, [("action.add", "applied")]),
        with_changeset(store, second.id, [("question.add", "applied"), ("action.close", "held")]),
    ]
    refused = with_changeset(store, third.id, [("action.add", "refused"), ("fact", "applied")])
    finish(store, rest)
    assert all(review_batches.review_of(store.read().get("changeset", c).data) == "new" for c in made)
    assert set(review_batches.shown(store)) == set(made)
    for c in made:
        cs = store.read().get("changeset", c).data
        assert (cs["reviewed"], cs["reviewed_by"], review_batches.review_of(cs)) == (True, "app", "seen")
    assert store.read().get("request", first.id).data["state"] == "done"
    # What could not be recorded is still for the person, and a step that asks them something is still open.
    assert not store.read().get("changeset", refused).data["reviewed"]
    assert store.read().get("changeset", made[1]).data["ops"][1]["status"] == "held"
    assert store.read().list("signal") == [] and review_batches.shown(store) == []


def test_opening_a_batch_marks_nothing_seen_and_never_splits_it(env):
    """The batch's requests stay one line: nothing about reading it changes the records."""
    ws, cfg, store = env
    first, second, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied")])
    with_changeset(store, second.id, [("action.add", "applied")])
    finish(store, rest)
    before = [(x.key, x.count) for x in every_line(ws, store, cfg)]
    assert source_intake.unseen(store.read()).get("m")
    assert [(x.key, x.count) for x in every_line(ws, store, cfg)] == before
    assert len(lines_of(env, "intake_review")) == 1 and lines_of(env, "review") == []


def test_a_batch_that_still_waits_for_a_yes_keeps_its_line_for_that_alone_once_shown(env):
    ws, cfg, store = env
    first, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied"), ("project.add", "held")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert sorted(i.kind for i in line.items) == ["batch_item", "held"]
    review_batches.shown(store)
    (still,) = lines_of(env, "intake_review")
    assert [i.kind for i in still.items] == ["held"] and still.changesets == []
    assert still.outcome == {"held": 1}


def test_a_reply_sent_back_stays_in_its_batch_so_a_correction_adds_no_line(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    first, second, *rest = batch(env)
    with_changeset(store, first.id, [("action.add", "applied")])
    with_changeset(store, second.id, [("action.add", "applied")])
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    before = len(every_line(ws, store, cfg))
    redo = send_back(store, store.read().get("request", first.id).data["changeset"], "Not a to-do", NOW)
    assert store.read().get("request", redo).data["intake"] == "m"
    assert len(every_line(ws, store, cfg)) <= before
    (after,) = lines_of(env, "intake_review", "review")
    assert after.kind == "intake_review" and after.count == 1 and line.count == 2


def _old_batches(env, how_many, days):
    """Plain requests, each with a to-do to look at, handed in `days` days before now."""
    ws, cfg, store = env
    made = []
    for n in range(how_many):
        with store.transaction() as tx:
            made.append(
                tx.create(
                    "request",
                    {
                        "task": "notes",
                        "origin": "pm",
                        "state": "queued",
                        "created_at": (NOW - timedelta(days=days + n)).isoformat(),
                    },
                    review_batches._PM,
                ).id
            )
        with_changeset(store, made[-1], [("action.add", "applied"), ("action.add", "refused")])
    return made


def test_batches_left_unopened_fold_into_one_line_oldest_first(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 3
    made = _old_batches(env, 3, 5)
    (line,) = lines_of(env, "batches", "review")
    assert line.kind == "batches" and line.count == 3 and line.group == "review"
    assert [p.request for p in line.parts] == list(reversed(made)), "the oldest first"
    assert len(line.changesets) == 3
    assert line.since == line.parts[0].since


def test_one_old_batch_and_a_new_one_are_not_folded(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 3
    _old_batches(env, 1, 5)
    _old_batches(env, 1, 0)
    assert sorted(x.kind for x in lines_of(env, "batches", "review")) == ["review", "review"]


def test_the_fold_can_be_turned_off(env):
    ws, cfg, store = env
    cfg.ui.today.fold_batches_after_days = 0
    _old_batches(env, 3, 9)
    assert [x.kind for x in lines_of(env, "batches", "review")] == ["review"] * 3


def test_not_right_on_one_item_sends_back_that_item_alone_and_it_leaves_the_review_at_once(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    with store.transaction() as tx:
        plain = tx.create(
            "request",
            {"task": "notes", "origin": "pm", "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id
    cs_id = with_changeset(store, plain, [("action.add", "applied"), ("action.add", "applied")])
    (line,) = lines_of(env, "review")
    assert [i.op for i in line.items] == [0, 1]
    redo = send_back(store, cs_id, "Not a to-do", NOW, ops=[0])
    # The rejected item is undone and gone from the review; its sibling still waits for a look, in the same change.
    outcomes = {o["index"]: o["status"] for o in store.read().get("changeset", cs_id).data["ops"]}
    assert outcomes == {0: "undone", 1: "applied"}
    (after,) = lines_of(env, "review")
    assert [i.op for i in after.items] == [1] and after.count == 1
    # The redo is told which item the note is about.
    asked = store.read().get("request", redo).data
    assert asked["about_items"] == ["action.add 0"] and "Not a to-do" in asked["note"]
    assert "action.add 0" in "\n".join(note_blocks(asked)) and "action.add 0" not in asked["note"]


def test_a_to_do_sent_back_leaves_the_to_do_list_at_once(env):
    from engine.applier import apply_as_person
    from engine.dispatcher import send_back
    from engine.names import People

    ws, cfg, store = env
    me = People(store, cfg).pm
    op = {
        "op": "action.add",
        "text": "Send the spine options",
        "owners": [me],
        "evidence": {"quote": "send the spine options"},
    }
    cs_id = apply_as_person(store, cfg, [op], "Added a to-do", note="send the spine options")
    (todo,) = [r.id for r in store.read().list("action") if r.data["text"] == "Send the spine options"]
    send_back(store, cs_id, "Not a to-do", NOW, ops=[0])
    # The to-do the assistant made is gone from the records the To-dos screen lists.
    assert all(
        r.data["text"] != "Send the spine options" or r.data["status"] != "open" for r in store.read().list("action")
    )
    assert store.read().get("changeset", cs_id).data["ops"][0]["status"] == "undone", todo


def test_a_to_do_in_a_review_carries_its_owner_and_project_beside_its_source(env):
    from engine.names import People

    ws, cfg, store = env
    view = store.read()
    me = People(store, cfg).pm
    project = view.list("project")[0].id
    first, *rest = batch(env)
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {"text": "Send the spine options", "owners": [{"person": me}], "project": project},
            review_batches._PM,
        ).id
    cs_id = with_changeset(store, first.id, [("action.add", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "records": [{"kind": "action", "id": todo}]}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    (row,) = line.items
    assert (row.person, row.project) == (me, project)
    assert row.title is not None, "the source the to-do came from"


def test_a_draft_in_a_review_carries_the_drafted_text(env):
    ws, cfg, store = env
    first, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("text.draft", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "op": {"op": "text.draft", "text": "Week one: the spine."}}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert [i.draft for i in line.items] == ["Week one: the spine."]


# ---- B3.1: a correction settles to one line with the same items in order ------------------------------------------


def _label(store, cs_id, index, label):
    found = store.read().get("changeset", cs_id)
    ops = [{**o, "label": label} if o["index"] == index else o for o in found.data["ops"]]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)


def _plain_request(store, origin="pm"):
    with store.transaction() as tx:
        return tx.create(
            "request",
            {"task": "notes", "origin": origin, "state": "queued", "created_at": NOW.isoformat()},
            review_batches._PM,
        ).id


def test_a_correction_in_a_plain_review_settles_to_one_line_with_the_replacement_in_place(env):
    """The plain `review` carry path: the items kept from the attempt that was sent back stand around the replacement,
    each once, in their first order, and the line says which earlier line it replaces so an open panel can follow."""
    from engine.dispatcher import retire_earlier_attempts, send_back

    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "applied")] * 3)
    for n in range(3):
        _label(store, cs_id, n, f"First try {n}")
    (before,) = lines_of(env, "review")
    assert [i.text for i in before.items] == ["First try 0", "First try 1", "First try 2"]
    redo = send_back(store, cs_id, "Not the second", NOW, ops=[1])
    redo_cs = with_changeset(store, redo, [("action.add", "applied")])
    _label(store, redo_cs, 0, "Its replacement")
    retire_earlier_attempts(store, redo)
    (after,) = lines_of(env, "review")
    assert after.key == f"review:{redo}" and after.replaces == [before.key]
    assert [i.text for i in after.items] == ["First try 0", "Its replacement", "First try 2"]
    assert len({i.key for i in after.items}) == 3 and after.count == 3
    # Asking again gives the same line, not a second one.
    assert [i.text for i in lines_of(env, "review")[0].items] == [i.text for i in after.items]


def test_a_correction_in_an_intake_batch_lists_the_replacement_in_place_and_once(env):
    from engine.dispatcher import send_back

    ws, cfg, store = env
    first, second, *rest = batch(env)
    cs_id = with_changeset(store, first.id, [("action.add", "applied")] * 3)
    for n in range(3):
        _label(store, cs_id, n, f"First try {n}")
    with_changeset(store, second.id, [("action.add", "applied")])
    _label(store, store.read().get("request", second.id).data["changeset"], 0, "Another mail's to-do")
    finish(store, rest)
    redo = send_back(store, cs_id, "Not the second", NOW, ops=[1])
    redo_cs = with_changeset(store, redo, [("action.add", "applied"), ("action.add", "applied")])
    _label(store, redo_cs, 0, "Its replacement")
    _label(store, redo_cs, 1, "First try 2")  # the redo also made one of the kept items again
    with store.transaction() as tx:
        cur = tx.get("request", first.id)
        tx.update(
            "request", first.id, {"state": "done", "superseded_by": redo}, review_batches._PM, read_version=cur.version
        )
    (line,) = lines_of(env, "intake_review")
    texts = [i.text for i in line.items]
    assert texts == ["First try 0", "Its replacement", "First try 2", "Another mail's to-do"], texts
    assert len({i.key for i in line.items}) == len(texts)


# ---- B3.6: a refused item is never one to look over ----------------------------------------------------------------


def test_a_batch_of_only_refused_items_counts_none_to_look_over_and_is_dismissed_whole(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "refused"), ("action.add", "refused")])
    (line,) = lines_of(env, "review")
    assert line.outcome == {"refused": 2} and line.changesets == [cs_id]
    assert [i.what for i in line.items] == ["refused", "refused"]


def test_a_to_do_that_is_open_already_is_never_offered_to_be_added_again(env):
    """Adding it would make a second one. It is told of again once the first is no longer open."""
    ws, cfg, store = env
    cs_id = with_changeset(store, _plain_request(store, "input"), [("fact", "applied"), ("action.add", "refused")])
    found = store.read().get("changeset", cs_id)
    ops = found.data["ops"]
    ops[1]["op"]["text"] = "Track the card payments."
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    assert len(lines_of(env, "review")) == 1
    todo, _ = add_todo.add(store, cfg, text="track the  card payments", owners=[cfg.workspace.user.person])
    assert lines_of(env, "review") == []
    apply_as_person(store, cfg, [{"op": "action.close", "id": todo}], "Done")
    assert len(lines_of(env, "review")) == 1


@pytest.mark.parametrize("other", ["day", "project", "owner", "paused"])
def test_a_to_do_that_only_reads_like_an_open_one_is_told_of(env, other):
    """Another day, project or owner makes it another to-do, and a paused one is nobody's to do now."""
    ws, cfg, store = env
    me = cfg.workspace.user.person
    people = [p.id for p in store.read().list("person") if p.id != me]
    todo, _ = add_todo.add(store, cfg, text="Call the dentist", owners=[me])
    cs_id = with_changeset(store, _plain_request(store, "input"), [("action.add", "refused")])
    says = {"text": "Call the dentist", "owners": [me], "project": None}
    says |= {"day": {"due": "2030-02-01"}, "project": {"project": "PRJ-1"}, "owner": {"owners": people[:1]}}.get(
        other, {}
    )
    with store.transaction() as tx:
        found = tx.get("changeset", cs_id)
        ops = found.data["ops"]
        ops[0]["op"] |= {"text": "Call the dentist", "owners": [me]}
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    assert lines_of(env, "review") == []  # the very same one
    with store.transaction() as tx:
        found = tx.get("changeset", cs_id)
        ops = found.data["ops"]
        ops[0]["op"] |= says
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
        if other == "paused":
            cur = tx.get("action", todo)
            hold = {"on_hold": {"waiting_for": "the new number", "since": "2030-01-01"}}
            tx.update("action", todo, hold, review_batches._PM, read_version=cur.version)
    (line,) = lines_of(env, "review")
    # The way on is the to-do that is there, never a second one in the same words (S-3100), also on the screen.
    assert [i.made for i in line.items] == [f"action:{todo}"]
    (shown,) = review_lines.shown_lines(store.read(), [line])
    assert [i.made for i in shown.items] == [f"action:{todo}"]


def test_a_fact_a_word_or_a_parcel_a_message_could_not_give_asks_nothing_but_a_to_do_or_an_appointment_does(env):
    """What was only worth knowing and couldn't be recorded from someone else's message is told in what the assistant
    did. A to-do or an appointment that couldn't be made is work that didn't happen: it still shows."""
    ws, cfg, store = env
    names = ("fact", "note", "glossary.add", "event.add", "event.add", "action.add")

    def made(request):
        cs_id = with_changeset(store, request, [(name, "refused") for name in names])
        found = store.read().get("changeset", cs_id)
        ops = found.data["ops"]
        ops[3]["op"]["delivery"] = {"tracking": "1Z999"}
        with store.transaction() as tx:
            tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
        return cs_id

    cs_id = made(_plain_request(store, "input"))
    (line,) = lines_of(env, "review")
    assert line.outcome == {"refused": 2} and [i.op for i in line.items] == [4, 5]
    data = store.read().get("changeset", cs_id).data
    # The person's own note is another matter: whatever of it couldn't be recorded is shown.
    assert [review_batches.look_word(o) for o in data["ops"]] == ["refused"] * 6
    assert review_batches.review_of(data) == "not_done"


def set_ops(store, cs_id, change) -> None:
    with store.transaction() as tx:
        found = tx.get("changeset", cs_id)
        ops = found.data["ops"]
        change(ops)
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)


def test_what_a_mail_could_not_change_is_a_line_only_when_the_person_would_miss_it(env):
    """S-3100: an end, a reply or a question that couldn't be recorded leaves nothing for them to add."""
    ws, cfg, store = env
    names = ("action.close", "action.news", "question.add", "project.add", "act.draft", "organization.set")
    cs_id = with_changeset(store, _plain_request(store, "input"), [(n, "refused") for n in names])
    assert lines_of(env, "review") == []
    assert review_batches.review_of(store.read().get("changeset", cs_id).data, "input") == "not_done"
    set_ops(store, cs_id, lambda ops: ops[0]["op"].update(op="action.move"))
    (line,) = lines_of(env, "review")
    assert [i.op for i in line.items] == [0]
    # Typed by the person, whatever of it couldn't be done is told them.
    plain = with_changeset(store, _plain_request(store), [("action.close", "refused")])
    assert plain in {c for line in lines_of(env, "review") for c in line.changesets}


@pytest.mark.parametrize("check", ["from-deleted-mail", "discarded-routing", "said-not-to", "asked-by-mail"])
def test_a_to_do_the_person_settled_before_is_no_line_when_a_mail_asks_for_it_again(env, check):
    """S-3100: mail they deleted, and what they said no to."""
    ws, cfg, store = env
    problem = {"check": check, "severity": "refuse", "op": 0, "message": "for the assistant"}
    for origin, lines in (("input", 0), (None, 1)):
        request = _plain_request(store, origin) if origin else _plain_request(store)
        cs_id = with_changeset(store, request, [("action.add", "refused")])
        set_ops(store, cs_id, lambda ops: ops[0].update(problems=[problem]))
        assert len(lines_of(env, "review")) == lines


def test_a_line_that_was_read_leaves_today_and_teaches_nothing(env):
    """S-3100: opening it and closing it again says nothing about what it held; Undo brings it back."""
    ws, cfg, store = env
    cs_id = with_changeset(store, _plain_request(store, "input"), [("action.add", "refused")])
    done = review_batches.dismiss(store, [cs_id], only_read=True)
    assert (done.changesets, done.signals) == ([cs_id], []) and lines_of(env, "review") == []
    assert review_batches.bring_back(store, done.changesets, done.signals) == 1
    assert len(lines_of(env, "review")) == 1


def test_a_change_with_only_a_small_thing_refused_is_looked_at_once_its_list_was_opened(env):
    """It has no line on Today to dismiss, so opening what the assistant did is what clears it from the count."""
    ws, cfg, store = env
    cs_id = with_changeset(store, _plain_request(store, "input"), [("fact", "applied"), ("fact", "refused")])
    assert lines_of(env, "review") == []
    assert review_batches.shown(store) == [cs_id]
    changed = store.read().get("changeset", cs_id).data
    assert changed["reviewed"] and not review_batches.is_new({"state": "done"}, changed)
    kept = with_changeset(store, _plain_request(store), [("fact", "applied"), ("action.add", "refused")])
    assert review_batches.shown(store) == [] and not store.read().get("changeset", kept).data.get("reviewed")


def test_words_the_person_handed_in_that_were_not_recorded_still_show_beside_a_paste(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("fact", "applied"), ("fact", "refused")])
    changed = store.read().get("changeset", cs_id)
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"trust": "untrusted"}, review_batches._PM, read_version=changed.version)
    (line,) = lines_of(env, "review")
    assert line.outcome == {"refused": 1}
    assert review_batches.shown(store) == []


def test_a_change_whose_every_step_was_refused_is_said_to_be_not_done(env):
    ws, cfg, store = env
    data = store.read().get("changeset", with_changeset(store, _plain_request(store), [("fact", "refused")])).data
    assert review_batches.review_of({**data, "status": "rejected"}) == "not_done"
    done = {**data, "status": "rejected", "ops": [{**data["ops"][0], "status": "undone"}]}
    assert review_batches.review_of(done) is None


def test_a_mixed_batch_counts_only_what_was_done_to_look_over_and_dismiss_lets_the_rest_go(env):
    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(
        store, plain, [("action.add", "applied"), ("action.add", "refused"), ("action.add", "applied")]
    )
    (line,) = lines_of(env, "review")
    assert line.outcome == {"actions_added": 2, "refused": 1} and line.count == 2
    assert line.changesets == [cs_id]
    assert sorted(i.what for i in line.items) == ["action", "action", "refused"]


def test_dismissing_a_batch_of_only_refused_items_takes_it_off_today_with_a_dismissed_signal_and_undo_restores_it(env):
    from engine import quality

    ws, cfg, store = env
    plain = _plain_request(store)
    cs_id = with_changeset(store, plain, [("action.add", "refused"), ("action.add", "refused")])
    assert len(lines_of(env, "review")) == 1
    done = review_batches.dismiss(store, [cs_id], NOW)
    assert done.changesets == [cs_id] and lines_of(env, "review") == []
    (signal,) = [s.data for s in store.read().list("signal")]
    assert (signal["kind"], signal["changeset"]) == ("dismissed", cs_id)
    # It is no correction, so nothing that counts those reads it.
    assert "dismissed" not in quality.CORRECTIONS
    assert review_batches.dismiss(store, [cs_id], NOW).changesets == [], "pressing it twice does nothing"
    assert review_batches.bring_back(store, done.changesets, done.signals) == 1
    assert len(lines_of(env, "review")) == 1
    assert store.read().get("signal", done.signals[0]).data["note"] == review_batches.TAKEN_BACK


def test_dismissing_keeps_what_was_done_and_refuses_a_batch_that_asks_the_person_something(env):
    ws, cfg, store = env
    cs_id = with_changeset(store, _plain_request(store), [("action.add", "applied"), ("action.add", "refused")])
    asks = with_changeset(store, _plain_request(store), [("action.add", "held"), ("action.add", "refused")])
    with pytest.raises(ValueError, match="only you can answer"):
        review_batches.dismiss(store, [asks], NOW)
    assert store.read().list("signal") == []
    assert review_batches.dismiss(store, [cs_id], NOW).changesets == [cs_id]
    assert [o["status"] for o in store.read().get("changeset", cs_id).data["ops"]] == ["applied", "refused"]


# ---- S-1263: each item is shown as it is now, once ----------------------------------------------------------------


def _made_todo(env, status, actor="pm", op="test.settle", changeset=None):
    """An intake with one to-do made by the assistant; the to-do's record then goes to `status` by `actor`'s hand."""
    from engine.names import People
    from engine.storage import WriteContext

    ws, cfg, store = env
    me = People(store, cfg).pm
    first, *rest = batch(env)
    with store.transaction() as tx:
        todo = tx.create("action", {"text": "Pay the bookseller", "owners": [{"person": me}]}, review_batches._PM).id
    cs_id = with_changeset(store, first.id, [("action.add", "applied")])
    found = store.read().get("changeset", cs_id)
    ops = [{**found.data["ops"][0], "records": [{"kind": "action", "id": todo}]}]
    with store.transaction() as tx:
        tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    if status != "open":
        with store.transaction() as tx:
            cur = tx.get("action", todo)
            ctx = WriteContext(actor=actor, trust="trusted", op=op, changeset=changeset)
            tx.update("action", todo, {"status": status}, ctx, read_version=cur.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    (row,) = line.items
    return row


def test_a_to_do_the_person_dropped_since_is_shown_as_dropped_by_them(env):
    row = _made_todo(env, "dropped")
    assert (row.settled, row.settled_by_you) == ("dropped", True)


def test_a_to_do_dropped_as_the_second_op_of_a_change_names_that_op_so_undo_takes_back_only_it(env):
    # The person's drop came in a change that also did something else: Undo must name the drop's op alone.
    row = _made_todo(env, "dropped", op="action.update#1", changeset="CS-drop")
    assert (row.settled, row.settled_by_you, row.settled_change, row.settled_op) == ("dropped", True, "CS-drop", 1)


def test_a_drop_whose_op_index_is_unknown_offers_no_op_so_no_whole_change_is_undone(env):
    row = _made_todo(env, "dropped", op="test.settle", changeset="CS-drop")
    assert (row.settled_change, row.settled_op) == ("CS-drop", None)


def test_a_to_do_dropped_by_the_assistant_is_not_called_the_persons(env):
    row = _made_todo(env, "dropped", actor="assistant")
    assert (row.settled, row.settled_by_you) == ("dropped", False)


def test_a_to_do_finished_since_says_done_and_one_still_open_says_nothing(env):
    assert _made_todo(env, "done").settled == "done"


def test_a_to_do_still_as_made_is_not_settled(tmp_path):
    ws, cfg, store = make(tmp_path, [mail("new", 2), mail("mid", 3), mail("old", 4), item("page")])
    try:
        row = _made_todo((ws, cfg, store), "open")
    finally:
        store.close()
    assert row.settled is None


def test_the_same_to_do_made_twice_in_the_same_words_is_listed_once(env):
    ws, cfg, store = env
    first, second, *rest = batch(env)
    for request in (first, second):
        cs_id = with_changeset(store, request.id, [("action.add", "applied")])
        found = store.read().get("changeset", cs_id)
        ops = [{**found.data["ops"][0], "label": "Reorder the book"}]
        with store.transaction() as tx:
            tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert [i.text for i in line.items] == ["Reorder the book"]


def test_two_to_dos_with_the_same_words_are_two_rows_so_neither_is_hidden(env):
    ws, cfg, store = env
    first, second, *rest = batch(env)
    for n, request in enumerate((first, second)):
        cs_id = with_changeset(store, request.id, [("action.add", "applied")])
        found = store.read().get("changeset", cs_id)
        made = [{"kind": "action", "id": f"act-twin-{n}"}]
        ops = [{**found.data["ops"][0], "label": "Reorder the book", "records": made}]
        with store.transaction() as tx:
            tx.update("changeset", cs_id, {"ops": ops}, review_batches._PM, read_version=found.version)
    finish(store, rest)
    (line,) = lines_of(env, "intake_review")
    assert [i.text for i in line.items] == ["Reorder the book", "Reorder the book"]


def test_a_held_new_person_is_asked_as_adding_them_and_a_stored_field_name_is_said_in_plain_words():
    from engine import held_ask

    ask = held_ask.describe(
        None, None, {"op": "person.add", "full_name": "Ada  Example", "evidence": {"quote": "Ada wrote"}}
    )
    assert (ask["ask"], ask["item"], ask["quote"]) == ("person", "Ada Example", "Ada wrote")
    said = held_ask.reason_of({"reason": "only you can set remind_at on a fact"})
    assert said == "Only you can set the reminder on a fact" and "remind_at" not in said
