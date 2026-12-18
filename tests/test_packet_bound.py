"""A packet is chosen within a bound, with three guardrails (design 6.6; S-1052, S-0783).

Past a section's budget the entries a run must never miss stay (the required rules, a correction newer than
`knowledge.correction_days`, the people the user only watches or reports to, and open work naming a person the input
names) and the rest are ranked by their match to the input; the ranking never changes between two builds; a section with
anything relevant keeps one such entry; and each run's knowledge log says what each section left out and why. The
workspace is grown far past small budgets so every section is cut. Names and ids come from the made records.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from engine import packet
from engine.intake import hand_in
from engine.knowledge_section import all_guidance, lessons_for, per_input_section, stable_section
from engine.packet_bound import NO_MATCH, OVER_BUDGET, Bound, Focus, Match, choose
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.aged_workspace import TODAY, WHEN, Amounts, age
from tests.conftest import DEMO_A

_TEST = WriteContext(actor="pm", trust="trusted", op="test.packet-bound")
GROWN = Amounts(
    people=90, projects=4, actions_open=90, actions_done=3, questions_open=60, questions_closed=3,
    lessons=140, glossary=3, facts=12, events=70, mails=0,
)  # fmt: skip


class Item:
    def __init__(self, ident: str, text: str = "", size: int = 10, when: int = 0):
        self.id, self.text, self.size, self.when = ident, text, size, when


def pick(items, budget, words=(), always=(), newest=None):
    """`choose` over `Item`s: a match is the words of the item's text the input shares."""
    focus = Focus.of((), (), " ".join(words))
    return choose(
        "section",
        items,
        budget=budget,
        size=lambda i: i.size,
        ident=lambda i: i.id,
        match=lambda i: focus.match(i.text),
        newest=newest or (lambda i: i.when),
        always=lambda i: i.id in always,
    )


# ---- the choice itself -----------------------------------------------------------------------------------------------


def test_everything_stays_while_a_section_fits_its_budget():
    items = [Item(f"X-{n}", "plain words here") for n in range(5)]
    chosen = pick(items, budget=50)
    assert chosen.kept == items
    assert (chosen.bound.candidates, chosen.bound.kept, chosen.bound.left_out) == (5, 5, 0)


def test_past_the_budget_the_closest_matches_stay_then_the_newest_and_each_cut_is_counted_with_its_reason():
    items = [
        Item("X-1", "heliotrope banner"),
        Item("X-2", "heliotrope"),
        Item("X-3", "unrelated words one", when=3),
        Item("X-4", "unrelated words two", when=9),
        Item("X-5", "unrelated words three", when=1),
    ]
    chosen = pick(items, budget=30, words=["heliotrope banner"])
    # The two matches first (the closer one is not needed to rank them here: both fit), then the newest of the rest.
    assert [i.id for i in chosen.kept] == ["X-1", "X-2", "X-4"]
    assert chosen.bound.left_out == 2 and chosen.bound.why == {NO_MATCH: 2}
    assert chosen.bound.left_out_ids == ["X-3", "X-5"]


def test_a_cut_entry_that_matched_is_counted_as_over_the_budget():
    items = [Item(f"X-{n}", "heliotrope") for n in range(4)]
    chosen = pick(items, budget=20, words=["heliotrope"])
    assert len(chosen.kept) == 2 and chosen.bound.why == {OVER_BUDGET: 2}


def test_the_same_input_always_gives_the_same_entries_whatever_order_they_are_listed_in():
    items = [Item(f"X-{n}", "heliotrope" if n % 3 == 0 else "other", when=n % 4) for n in range(1, 40)]
    first = pick(items, budget=70, words=["heliotrope"])
    again = pick(list(reversed(items)), budget=70, words=["heliotrope"])
    assert sorted(i.id for i in first.kept) == sorted(i.id for i in again.kept)
    assert first.bound == pick(items, budget=70, words=["heliotrope"]).bound


def test_what_is_always_kept_stays_even_when_it_alone_passes_the_budget():
    items = [Item("X-1", "nothing", size=100), Item("X-2", "heliotrope", size=5), Item("X-3", "nothing", size=5)]
    chosen = pick(items, budget=20, words=["heliotrope"], always={"X-1"})
    assert [i.id for i in chosen.kept] == ["X-1", "X-2"]


def test_a_section_with_anything_relevant_keeps_at_least_one_such_entry_even_over_its_budget():
    items = [Item("X-1", "heliotrope", size=500), Item("X-2", "other", size=5)]
    chosen = pick(items, budget=50, words=["heliotrope"])
    assert [i.id for i in chosen.kept] == ["X-1"]


def test_the_match_orders_people_before_projects_before_words():
    assert Match(1, 0, 0) > Match(0, 5, 9) > Match(0, 0, 3) > Match()
    assert not Match() and Match(0, 0, 1)


# ---- the knowledge sections, on records ------------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    s = Store(ws.db_path, cfg=ws.config(env={}))
    yield s
    s.close()


def make(store, kind, data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _TEST).id


def lesson(store, text, *, days_ago=100, correction=False) -> str:
    then = (WHEN - timedelta(days=days_ago)).isoformat()
    data = {
        "text": text,
        "origin": "person",
        "status": "active",
        "kept_by": next(p.id for p in store.read().list("person")),
        "kept_at": then,
        "learned_at": then,
    }
    if correction:
        data["activated"] = "correction"
    return make(store, "lesson", data)


def settings_of(store, **budgets):
    cfg = store.plugins.cfg
    return cfg.dispatch.knowledge.model_copy(update=budgets)


def test_lessons_past_their_budget_are_chosen_for_the_input_and_recent_corrections_always_stay(store):
    fresh = lesson(store, "Quartz orders go to the east desk.", days_ago=2, correction=True)
    old_correction = lesson(store, "Amber orders go to the west desk.", days_ago=200, correction=True)
    matching = lesson(store, "A heliotrope banner always needs the printer's proof first.")
    others = [lesson(store, f"Filler lesson number {n} about unrelated chairs and tables.") for n in range(60)]
    settings = settings_of(store, lessons_budget=900, correction_days=14)

    stable = stable_section(store.read(), "notes", settings, today=TODAY)
    per_input = per_input_section(
        store.read(), "notes", [], [], "Please check the heliotrope banner.", TODAY, settings, moved=stable.moved
    )

    assert fresh in stable.ids and matching not in stable.ids and old_correction not in stable.ids
    assert matching in per_input.ids, "the lesson that matches the input is chosen for it"
    assert fresh not in per_input.ids and "Quartz orders" in stable.text
    (bound,) = [s for s in per_input.sections if s.section == "lessons"]
    assert bound.candidates == 63 and bound.left_out > 0 and bound.kept == bound.candidates - bound.left_out
    assert old_correction in bound.left_out_ids or old_correction in bound.left_out_ids + others
    assert set(bound.why) <= {NO_MATCH, OVER_BUDGET}


def test_lessons_that_fit_their_budget_are_all_in_the_always_sent_part_as_before(store):
    ids = [lesson(store, f"A short lesson number {n}.") for n in range(5)]
    settings = settings_of(store)
    stable = stable_section(store.read(), "notes", settings, today=TODAY)
    per_input = per_input_section(store.read(), "notes", [], [], "anything", TODAY, settings)
    assert stable.ids == ids and not [s for s in per_input.sections if s.section == "lessons"]


def test_the_lessons_a_sorting_run_is_given_follow_its_batch_and_say_what_was_left_out(store):
    keep = lesson(store, "A heliotrope sender writes about banners, set them aside as notices.")
    for n in range(50):
        lesson(store, f"Filler lesson number {n} about unrelated chairs and tables.")
    record: list = []
    text, ids = lessons_for(
        store.read(),
        "notes",
        focus=Focus.of((), (), "heliotrope weekly"),
        settings=settings_of(store, lessons_budget=900),
        today=TODAY,
        record=record,
    )
    assert keep in ids and len(ids) < 51 and keep in text
    assert record[0].section == "lessons" and record[0].left_out == 51 - len(ids)


def test_the_guidance_a_learning_run_judges_keeps_every_rule_and_the_lessons_for_the_correction(store):
    rule = make(
        store,
        "rule",
        {"name": "keep-it-short", "text": "Keep every note short.", "origin": "person", "status": "active"},
    )
    keep = lesson(store, "A heliotrope banner always needs the printer's proof first.")
    for n in range(50):
        lesson(store, f"Filler lesson number {n} about unrelated chairs and tables.")
    record: list = []
    text, ids, rule_ids = all_guidance(
        store.read(),
        focus=Focus.of((), (), "the heliotrope banner was filed wrongly"),
        settings=settings_of(store, lessons_budget=900),
        today=TODAY,
        record=record,
    )
    assert rule in ids and rule_ids == [rule] and keep in ids and "Keep every note short." in text
    assert record[0].left_out > 0


def test_facts_the_input_does_not_match_are_counted_and_the_log_says_why(store):
    project = make(store, "project", {"name": "The banner job"})
    for n in range(30):
        make(store, "fact", {"text": f"Filler fact {n} about chairs and tables in the hall.", "project": project})
    make(store, "fact", {"text": "The heliotrope banner is due on the 16th.", "project": project})
    settings = settings_of(store, facts_budget=400)
    found = per_input_section(store.read(), "notes", [project], [], "the heliotrope banner", TODAY, settings)
    (bound,) = [s for s in found.sections if s.section == "facts"]
    assert bound.candidates == 31 and bound.left_out == found.facts_left_out > 0
    assert "heliotrope banner is due" in found.text and bound.why == {NO_MATCH: bound.left_out}


# ---- the survival checks: a packet whose workspace is past every budget --------------------------------------------


@pytest.fixture
def grown(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={})
    knowledge = cfg.dispatch.knowledge
    for key, value in {
        "lessons_budget": 1500,
        "people_budget": 1500,
        "actions_budget": 1500,
        "questions_budget": 1500,
        "calendar_budget": 1500,
    }.items():
        setattr(knowledge, key, value)
    store = Store(ws.db_path, cfg=cfg)
    age(ws, store, cfg, GROWN)
    view = store.read()
    named = make(
        store,
        "person",
        {"full_name": "Quillon Vexley", "role": "Printer", "how_to_reach": {"email": ["quillon@example.com"]}},
    )
    watched = make(
        store,
        "person",
        {"full_name": "Marrow Pellet", "stance": "watch", "how_to_reach": {"email": ["marrow@example.com"]}},
    )
    rule = make(
        store,
        "rule",
        {
            "name": "approve-first",
            "text": "Never reply to a vendor before the owner approves.",
            "origin": "person",
            "status": "active",
        },
    )
    kept_by = view.list("person")[0].id
    fresh = lesson_with(store, kept_by, "Quartz orders go to the east desk.", days_ago=3)
    stale = lesson_with(store, kept_by, "Amber orders go to the west desk.", days_ago=300)
    matching = lesson_with(
        store, kept_by, "A heliotrope banner always needs the printer's proof first.", days_ago=300, correction=False
    )
    work = make(
        store,
        "action",
        {
            "text": "Collect the sample tray from the loading bay",
            "owners": [{"person": named}],
            "project": view.list("project")[0].id,
        },
    )
    yield (
        ws,
        cfg,
        store,
        {
            "named": named,
            "watched": watched,
            "rule": rule,
            "fresh": fresh,
            "stale": stale,
            "matching": matching,
            "work": work,
        },
    )
    store.close()


def lesson_with(store, kept_by, text, *, days_ago, correction=True) -> str:
    then = (WHEN - timedelta(days=days_ago)).isoformat()
    data = {
        "text": text,
        "origin": "person",
        "status": "active",
        "kept_by": kept_by,
        "kept_at": then,
        "learned_at": then,
    }
    if correction:
        data["activated"] = "correction"
    return make(store, "lesson", data)


def build_note(grown, words="Please ask Quillon Vexley to confirm the heliotrope banner proof."):
    ws, cfg, store, ids = grown
    handed = hand_in(ws, store, pasted=words, now=WHEN)
    return packet.build(ws, store, cfg, handed.request, TODAY)


def shown(built) -> str:
    return built.task.stable + "\n" + built.task.request


def test_survival_a_required_rule_a_fresh_correction_a_scope_control_and_open_work_naming_the_person_reach_the_packet(
    grown,
):
    ids = grown[3]
    text = shown(build_note(grown))
    assert "Never reply to a vendor before the owner approves." in text, "the required rule"
    assert "Quartz orders go to the east desk." in text, "the correction made three days ago, with no word in common"
    assert f"{ids['watched']} | Marrow Pellet" in text and "ask them nothing" in text, "the person only watched"
    assert f"- {ids['work']} " in text, "the to-do that names the person the input names"
    assert f"{ids['named']} | Quillon Vexley" in text, "the person the input names"
    assert "Amber orders go to the west desk." not in text, "an old correction with no match is only a candidate"


def test_survival_the_lesson_that_matches_the_input_is_kept_and_the_sections_are_cut(grown):
    ids = grown[3]
    built = build_note(grown)
    assert "A heliotrope banner always needs the printer's proof first." in shown(built)
    sections = {s.section: s for s in built.knowledge.sections}
    assert {"lessons", "people", "open to-dos", "open questions", "calendar"} <= set(sections)
    for name in ("lessons", "people", "open to-dos", "open questions", "calendar"):
        one = sections[name]
        assert one.left_out > 0 and one.kept + one.left_out == one.candidates, name
        assert set(one.why) <= {NO_MATCH, OVER_BUDGET}
    assert 0 < len(sections["lessons"].left_out_ids) <= 100 and ids["fresh"] not in sections["lessons"].left_out_ids
    assert built.task.knowledge["sections"], "kept with the run's log, not in the packet text"
    assert "left_out" not in shown(built) and "no match to the input" not in shown(built)


def test_the_same_input_on_the_same_workspace_gives_the_same_packet(grown):
    ws, cfg, store, ids = grown
    handed = hand_in(ws, store, pasted="Please ask Quillon Vexley to confirm the heliotrope banner proof.", now=WHEN)
    first = packet.build(ws, store, cfg, handed.request, TODAY)
    again = packet.build(ws, store, cfg, handed.request, TODAY)
    assert first.task.stable == again.task.stable and first.task.request == again.task.request
    assert first.knowledge.sections == again.knowledge.sections


def test_an_ask_is_bounded_the_same_way(grown):
    from engine import conversation

    ws, cfg, store, ids = grown
    request = conversation.say(store, "person", ids["named"], "What is waiting on Quillon Vexley?")
    built = packet.build(ws, store, cfg, request, TODAY)
    text = shown(built)
    assert f"- {ids['work']} " in text and f"{ids['watched']} | Marrow Pellet" in text
    assert {s.section for s in built.knowledge.sections} >= {"people", "open to-dos", "open questions"}
    assert len(text) < 200_000


def test_a_workspace_inside_its_budgets_gives_the_packet_it_always_gave(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    try:
        age(ws, store, cfg, Amounts(people=5, projects=2, actions_open=5, actions_done=2, questions_open=3,
                                    questions_closed=1, lessons=5, glossary=3, facts=4, events=3, mails=0))  # fmt: skip
        handed = hand_in(ws, store, pasted="Please confirm the printer proof.", now=WHEN)
        built = packet.build(ws, store, cfg, handed.request, TODAY)
    finally:
        store.close()
    assert all(s.left_out == 0 for s in built.knowledge.sections)
    assert "More lessons that match this input" not in shown(built)


def test_a_bound_names_what_it_chose_by(grown):
    ws, cfg, store, ids = grown
    bound = Bound(Focus.of([ids["named"]], [], "heliotrope"), cfg.dispatch.knowledge)
    kept = bound.choose(
        "open to-dos",
        store.read().list("action"),
        500,
        lambda a: 100,
        lambda a: bound.focus.match(a.data["text"], [o["person"] for o in a.data["owners"]]),
        lambda a: bound.focus.names(*(o["person"] for o in a.data["owners"])),
        lambda a: [o["person"] for o in a.data["owners"]],
    )
    assert any(a.id == ids["work"] for a in kept) and ids["named"] in bound.named


# ---- a cut list says it was cut, gives the true counts and keeps what is due first (S-0783, S-1052) ----------------


def _crowd(tmp_path, *, total, overdue, later_text):
    """A workspace on the default budgets with `total` open to-dos: `overdue` of them overdue (the oldest ids) and the
    rest due well after the week, worded by `later_text(n)`."""
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    person = store.read().list("person")[0].id
    project = store.read().list("project")[0].id
    late = []
    with store.transaction() as tx:
        for n in range(total):
            is_overdue = n < overdue
            tx.create(
                "action",
                {
                    "text": f"Pay the invoice number {n}" if is_overdue else later_text(n),
                    "owners": [{"person": person}],
                    "project": project,
                    "due": (
                        TODAY - timedelta(days=30 - n) if is_overdue else TODAY + timedelta(days=60 + n)
                    ).isoformat(),
                },
                _TEST,
            )
    # The template's own to-dos are in the workspace too: the counts and the overdue ones are read from the records.
    for found in store.read().list("action"):
        if found.data["status"] not in ("done", "dropped") and found.data.get("due") and found.data["due"] < str(TODAY):
            late.append(found.id)
    opened = sum(1 for a in store.read().list("action") if a.data["status"] not in ("done", "dropped"))
    return ws, cfg, store, person, late, opened


def _open_count(crowd):
    return crowd[5]


def _ask(crowd, question):
    from engine import conversation

    ws, cfg, store, person, late, _opened = crowd
    return shown(packet.build(ws, store, cfg, conversation.say(store, "person", person, question), TODAY))


def _open_actions_of(text):
    return text.split("# Open actions\n", 1)[1].split("\n\n# ", 1)[0]


def test_a_cut_to_do_list_says_so_gives_the_true_counts_and_keeps_the_overdue_ones(tmp_path):
    crowd = _crowd(tmp_path, total=300, overdue=5, later_text=lambda n: f"Plan the outing number {n}")
    try:
        built = _ask(crowd, "What's overdue?")
    finally:
        crowd[2].close()
    section = _open_actions_of(built)
    assert all(f"- {i} " in section for i in crowd[4])
    shown_count = sum(1 for line in section.splitlines() if line.startswith("- ACT-"))
    total = _open_count(crowd)
    assert total >= 300 and len(crowd[4]) >= 5
    assert f"({shown_count} of {total} open to-dos shown; the list is cut, so it is partial)" in section
    assert f"{total} open, {len(crowd[4])} overdue, 0 due this week" in section


def test_how_many_open_to_dos_gets_the_true_count_when_the_list_is_cut(tmp_path):
    crowd = _crowd(tmp_path, total=300, overdue=5, later_text=lambda n: f"Plan the outing number {n}")
    try:
        section = _open_actions_of(_ask(crowd, "How many open to-dos do I have?"))
    finally:
        crowd[2].close()
    total = _open_count(crowd)
    assert f"of {total} open to-dos shown" in section and f"{total} open, {len(crowd[4])} overdue" in section


@pytest.mark.parametrize(
    "question",
    [
        "What's overdue?",
        "Which reports are overdue?",
        "What do I need to send this week?",
        "Am I late on any reviews or reports?",
    ],
)
def test_overdue_to_dos_survive_a_crowd_of_later_ones_that_share_the_questions_words(tmp_path, question):
    crowd = _crowd(
        tmp_path,
        total=300,
        overdue=6,
        later_text=lambda n: f"Send the reports and reviews for batch number {n} to the office",
    )
    try:
        section = _open_actions_of(_ask(crowd, question))
    finally:
        crowd[2].close()
    assert all(f"- {i} " in section for i in crowd[4]), question
    assert f"{_open_count(crowd)} open, {len(crowd[4])} overdue" in section and len(crowd[4]) >= 6


def test_a_to_do_list_that_fits_has_no_cut_line_and_no_counts(tmp_path):
    crowd = _crowd(tmp_path, total=20, overdue=2, later_text=lambda n: f"Plan the outing number {n}")
    try:
        section = _open_actions_of(_ask(crowd, "What's overdue?"))
    finally:
        crowd[2].close()
    assert "shown" not in section and "Counts over all" not in section
    assert sum(1 for line in section.splitlines() if line.startswith("- ACT-")) == _open_count(crowd)


def test_the_set_aside_share_is_half_the_budget_overdue_then_this_week_earliest_first():
    # 10 entries of size 10, budget 100 would fit all; budget 60 cuts. Entries X-7..X-9 are urgent (keys 1, 2, 3).
    items = [Item(f"X-{n}", "plain", when=n) for n in range(10)]
    keys = {"X-7": 3, "X-8": 1, "X-9": 2}
    chosen = choose(
        "section",
        items,
        budget=60,
        size=lambda i: i.size,
        ident=lambda i: i.id,
        match=lambda i: Match(),
        newest=lambda i: i.when,
        urgency=lambda i: keys.get(i.id),
    )
    assert len(chosen.kept) == 6 and {"X-7", "X-8", "X-9"} <= {i.id for i in chosen.kept}
    # With a small share only the earliest-due fit, and the budget as a whole is unchanged.
    tight = choose(
        "section",
        items,
        budget=60,
        size=lambda i: i.size,
        ident=lambda i: i.id,
        match=lambda i: Match(),
        newest=lambda i: -i.when,
        urgency=lambda i: keys.get(i.id),
        urgent_share=0.2,
    )
    kept_ids = {i.id for i in tight.kept}
    assert len(tight.kept) == 6 and "X-8" in kept_ids and "X-7" not in kept_ids
