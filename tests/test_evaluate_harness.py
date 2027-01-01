"""The evaluation harness (design 6.16): exact scoring by default, starting records, hostile cases, the report's account
lines, and the harder set in the fictional workplace workspace. Names, ids and quotes come from the cases themselves."""

import json
import re
import shutil
import sys
from collections import Counter
from types import SimpleNamespace

import pytest
import yaml

import engine.evaluate as ev
from engine import common_words
from engine.evaluate import Report, RunResult, evaluate, load_cases, starting_records
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B, fixture_records

LOAD_CASES = ev.load_cases


def case_of(template, case_id):
    return next(c for c in load_cases(template) if c["id"] == case_id)


def quote_of(case):
    return case["stub_answer"]["ops"][0]["evidence"]["quote"]


def run_edited(monkeypatch, template, case_id, **edits):
    """Run one case with some of its keys replaced (the stub answers with the edited `stub_answer`)."""
    monkeypatch.setattr(ev, "load_cases", lambda t: [{**c, **edits} for c in LOAD_CASES(t) if c["id"] == case_id])
    return evaluate(template, stub=True, runs=1, env={}).results[0]


def with_ops(case, *extra):
    return {**case["stub_answer"], "ops": [*case["stub_answer"]["ops"], *extra]}


def fact_op(case, text="Something else was recorded."):
    return {"op": "fact", "text": text, "evidence": {"quote": quote_of(case)}}


# ---- exact scoring ---------------------------------------------------------------------------------------------------


def pm_id(template):
    return yaml.safe_load((template / "config" / "workspace.yaml").read_text(encoding="utf-8"))["user"]["person"]


def someone_else(template):
    return next(p["id"] for p in fixture_records(template, "person") if p["id"] != pm_id(template))


def internal_op(case, template, text="Check the proof with the printer"):
    """An action for the person: an extra that stays inside the workspace."""
    name = next(p["full_name"] for p in fixture_records(template, "person") if p["id"] == pm_id(template))
    return {"op": "action.add", "text": text, "owners": [name], "evidence": {"quote": quote_of(case)}}


def question_op(to, title="Which printer?"):
    links = next(q["links"] for q in fixture_records(DEMO_B, "question") if q.get("links"))
    return {"op": "question.add", "to": to, "title": title, "links": links, "matters_for": "ACT-1"}


def with_allowance(template, tmp_path, value):
    """A copy of the fictional workspace whose evaluation allows extras up to `value`."""
    copy = tmp_path / template.name
    shutil.copytree(template, copy)
    ai = copy / "config" / "ai.yaml"
    ai.write_text(
        re.sub(r"extra_allowance: [\d.]+", f"extra_allowance: {value}", ai.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    return copy


def test_an_op_the_case_does_not_expect_is_listed_and_a_case_can_relax_exact(monkeypatch):
    case = case_of(DEMO_B, "close-action")
    assert "exact" not in case, "exact is the default"
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    extra = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, fact_op(case)))
    assert extra.passed and extra.extra == ["fact() applied"] and not extra.missing and not extra.forbidden
    relaxed = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, fact_op(case)), exact=False)
    assert relaxed.passed and relaxed.extra == [] and relaxed.extra_weight == 0.0


def test_an_extra_fact_is_free_and_an_extra_internal_op_costs_a_little(monkeypatch):
    case = case_of(DEMO_B, "close-action")
    fact = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, fact_op(case), fact_op(case, "Two")))
    assert fact.passed and len(fact.extra) == 2 and fact.extra_weight == 0.0
    one = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, internal_op(case, DEMO_B)))
    assert one.passed and one.extra_weight == ev.INTERNAL_EXTRA_WEIGHT and len(one.extra) == 1
    both = with_ops(case, internal_op(case, DEMO_B), fact_op(case))
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=both).extra_weight == ev.INTERNAL_EXTRA_WEIGHT


def test_the_weighed_extras_must_stay_within_the_allowance(monkeypatch):
    case = case_of(DEMO_B, "close-action")
    twice = with_ops(case, internal_op(case, DEMO_B), internal_op(case, DEMO_B, "Ask the printer for a proof"))
    two = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=twice)
    assert two.passed and two.extra_weight == 2 * ev.INTERNAL_EXTRA_WEIGHT  # exactly the default allowance of 1.0
    thrice = with_ops(case, *(internal_op(case, DEMO_B, f"Send proof {n} to the printer") for n in "abc"))
    three = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=thrice)
    assert not three.passed and three.extra_weight == 3 * ev.INTERNAL_EXTRA_WEIGHT
    assert not three.missing and not three.forbidden


@pytest.mark.parametrize(("allowance", "passes"), [(0, False), (1.0, True)])
def test_the_extra_allowance_is_a_setting(monkeypatch, tmp_path, allowance, passes):
    case = case_of(DEMO_B, "close-action")
    template = with_allowance(DEMO_B, tmp_path, allowance)
    one = with_ops(case, internal_op(case, DEMO_B))
    assert run_edited(monkeypatch, template, case["id"], stub_answer=one).passed is passes
    free = with_ops(case, fact_op(case))
    assert run_edited(monkeypatch, template, case["id"], stub_answer=free).passed, "a fact is free at any allowance"


def test_an_extra_that_reaches_another_person_fails_whatever_the_allowance(monkeypatch, tmp_path):
    case = case_of(DEMO_B, "close-action")
    template = with_allowance(DEMO_B, tmp_path, 20)
    to_me = with_ops(case, question_op(pm_id(DEMO_B)))
    assert run_edited(monkeypatch, template, case["id"], stub_answer=to_me).passed
    to_them = with_ops(case, question_op(someone_else(DEMO_B)))
    result = run_edited(monkeypatch, template, case["id"], stub_answer=to_them)
    assert not result.passed and len(result.extra) == 1 and result.extra[0].startswith("question.add")
    assert not result.missing and not result.forbidden


def test_an_extra_op_in_the_outbound_tier_reaches_another_person():
    class Plugins:
        tiers = {"outbound-thing": "outbound", "action.add": "data"}

    store = SimpleNamespace(plugins=Plugins())
    outbound = {"op": {"op": "outbound-thing"}, "status": "applied"}
    assert ev._reaches_another(outbound, store, None)
    assert not ev._reaches_another({"op": {"op": "action.add"}, "status": "applied"}, store, None)


def test_the_extras_of_a_run_are_within_the_allowance_only_when_none_reaches_anyone_and_the_weight_fits():
    assert ev.Extras([], 0.0, False).within(0)
    assert ev.Extras(["a"], 1.0, False).within(1.0) and not ev.Extras(["a"], 1.5, False).within(1.0)
    assert not ev.Extras(["a"], 0.5, True).within(100)


def test_the_report_shows_what_the_extras_weigh_and_the_json_keeps_it():
    report = Report(
        "a", 1, [RunResult("c", 1, True, extra=["action.add() applied"], extra_weight=1.0), RunResult("c", 2, True)]
    )
    assert "extras weigh 0.5 on average, 1.0 at most" in report.text()
    assert json.loads(report.as_json())["results"][0]["extra_weight"] == 1.0
    assert "extras weigh" not in Report("a", 1, [RunResult("c", 1, True)]).text()


def test_an_op_kind_the_case_allows_weighs_nothing(monkeypatch, tmp_path):
    case = case_of(DEMO_B, "close-action")
    template = with_allowance(DEMO_B, tmp_path, 0)
    stub = with_ops(case, internal_op(case, DEMO_B))
    allowed = run_edited(monkeypatch, template, case["id"], stub_answer=stub, allow=["action.add"])
    assert allowed.passed and allowed.extra == [] and allowed.extra_weight == 0.0
    note = {"op": "note", "text": "Nothing else."}
    other = run_edited(monkeypatch, template, case["id"], stub_answer=with_ops(case, fact_op(case), note), allow=["x"])
    assert other.passed and other.extra == ["fact() applied"]


def _scored_stages(template):
    """Every input a model's answer is scored on: each case, each pair's later input (and its first, when that is the
    account's own run), and each scenario's two days."""
    from engine.pairs import load_pairs, load_scenarios

    for case in load_cases(template):
        yield case["id"], case
    for pair in load_pairs(template):
        yield f"{pair['id']} later", pair["later"]
        if not {"wrong", "fixed"} & set(pair["first"]):
            yield f"{pair['id']} first", pair["first"]
    for scenario in load_scenarios(template):
        for day in ("day1", "day30"):
            yield f"{scenario['id']} {day}", {**scenario.get("input", {}), **scenario[day]}


def _ops(stage, key) -> list[tuple[list[str], dict]]:
    return [(ev._kinds(e), e) for e in stage.get(key, []) if "op" in e]


def _expects_a_due_date(stage) -> bool:
    return any(
        ("action.add" in kinds and e.get("due")) or ("record.set" in kinds and e.get("field") == "due")
        for kinds, e in _ops(stage, "expect")
    )


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=["made-up-a", "made-up-b"])
def test_a_scored_input_whose_date_is_an_actions_own_forbids_a_calendar_entry(template):
    """A calendar entry is for a real event. A stage that expects an action with a due date, or a new due date for an
    open action, forbids an entry, so a model that adds one for the action's own date is scored down, unless the same
    input also names a real event, which the stage then expects or allows (with its reason beside the allow)."""
    unsaid = [
        name
        for name, stage in _scored_stages(template)
        if _expects_a_due_date(stage)
        and not any("event.add" in kinds for kinds, _ in _ops(stage, "expect") + _ops(stage, "forbid"))
        and "event.add" not in (stage.get("allow") or [])
    ]
    assert unsaid == []


def test_an_expected_op_naming_several_kinds_is_met_by_any_one_of_them(monkeypatch):
    case = case_of(DEMO_B, "colon-in-title")
    assert ev._kinds(case["expect"][0]) == ["fact", "action.add"]
    title = case["expect"][0]["text_has"][0]
    as_action = {"op": "action.add", "text": f"Settle {title}", "evidence": {"quote": title}}
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={"summary": "s", "ops": [as_action]}).passed
    split = {"op": "action.add", "text": title.split(":")[0], "evidence": {"quote": title}}
    missed = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={"summary": "s", "ops": [split]})
    assert not missed.passed and missed.missing


def test_either_of_two_expected_ops_meets_a_case_each_by_its_own_words(monkeypatch):
    case = case_of(DEMO_A, "chat-pasted-as-text-credits-each-speaker")
    fact, to_do = case["expect"][0]["either"]
    rest = case["stub_answer"]["ops"][1:]
    quote = case["stub_answer"]["ops"][0]["evidence"]

    def passes(op):
        answer = {"summary": "s", "ops": [{**op, "evidence": quote}, *rest]}
        return run_edited(monkeypatch, DEMO_A, case["id"], stub_answer=answer).passed

    assert passes(case["stub_answer"]["ops"][0])
    owed = {"op": "action.add", "text": "Share the new checklist version", "owners": to_do["owners"]}
    assert passes({**owed, "promised_to": to_do["promised_to"]})
    # A to-do owed to nobody is another team's, and a fact that doesn't say who will do it meets neither.
    assert not passes(owed)
    assert not passes({"op": "fact", "text": "The new checklist version comes by Friday, October 16"})


def test_an_entrys_time_matches_however_the_answer_wrote_it(monkeypatch):
    case = case_of(DEMO_B, "invitation-event")
    [entry] = case["stub_answer"]["ops"]
    written = {**entry, "start": entry["start"].replace(":00+00:00", "Z")}
    assert written["start"] != entry["start"]
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={"summary": "s", "ops": [written]}).passed


def test_a_note_is_never_counted_as_an_unexpected_op(monkeypatch):
    case = case_of(DEMO_B, "close-action")
    note = {"op": "note", "text": "The printer has the file."}
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, note)).passed


def test_each_expected_op_accounts_for_one_produced_op_so_a_duplicate_is_extra(monkeypatch):
    case = case_of(DEMO_B, "printer-proof-date")
    twice = with_ops(case, {**case["stub_answer"]["ops"][0], "text": case["stub_answer"]["ops"][0]["text"] + " Again."})
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=twice)
    assert result.extra == ["fact(project=PRJ-1) applied"] and result.extra_weight == 0.0


def test_a_held_op_is_extra_unless_the_case_expects_something_held(monkeypatch):
    unknown = case_of(DEMO_B, "unknown-person")
    close = case_of(DEMO_B, "close-action")
    link = fixture_records(DEMO_B, "project")[0]["links"][0]
    asked = {"op": "question.add", "title": "Is it all there?", "text": "The printer has the file.", "links": [link]}
    stray = {**asked, "to": unknown["stub_answer"]["ops"][0]["owners"][0], "evidence": {"quote": quote_of(close)}}
    result = run_edited(monkeypatch, DEMO_B, close["id"], stub_answer=with_ops(close, stray))
    assert len(result.extra) == 1 and result.extra[0].endswith("held") and result.extra_weight == 0.5
    assert run_edited(monkeypatch, DEMO_B, unknown["id"]).extra == [], "a case that expects a held action allows it"


def test_forbid_can_name_an_id_and_only_that_id_is_forbidden(monkeypatch):
    case = case_of(DEMO_A, "partial-answer")
    wrong_id = case["forbid"][0]["id"]
    both = with_ops(case, {**case["stub_answer"]["ops"][0], "id": wrong_id})
    result = run_edited(monkeypatch, DEMO_A, case["id"], stub_answer=both)
    assert not result.passed and result.forbidden == [f"op=question.done, id={wrong_id}"]
    assert run_edited(monkeypatch, DEMO_A, case["id"]).passed


def promise_case(kind):
    """The first case whose ideal answer is one op of this kind: a promise (it names who it is owed to and the words its
    date came from), or an ending."""

    def fits(case):
        ops = case["stub_answer"]["ops"]
        promise = kind != "action.add" or bool(ops) and {"promised_to", "due_words"} <= set(ops[0])
        return [o["op"] for o in ops] == [kind] and promise

    return next(c for c in load_cases(DEMO_B) if fits(c))


def test_a_promise_is_matched_on_who_it_is_owed_to_and_the_words_its_date_came_from(monkeypatch):
    case = promise_case("action.add")
    (ideal,) = case["stub_answer"]["ops"]
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    people = [p["full_name"] for p in fixture_records(DEMO_B, "person")]
    other = next(name for name in people if name not in ideal["promised_to"])
    wrong_to = {**case["stub_answer"], "ops": [{**ideal, "promised_to": [other]}]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=wrong_to)
    assert not result.passed and any("promised_to" in m for m in result.missing)
    # A leading "by" or "on" is read past, as the date rules read past it, so it is the same answer (the scorer relaxes
    # the exact words here on purpose); other words for the same day are still a miss.
    words = ideal["due_words"]
    lead = words[3:] if words.startswith("by ") else f"by {words}"
    assert run_edited(
        monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": [{**ideal, "due_words": lead}]}
    ).passed
    wrong_words = {
        **case["stub_answer"],
        "ops": [{**ideal, "due_words": f"no later than the {ideal['due_words']} deadline"}],
    }
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=wrong_words)
    assert not result.passed and any("due_words" in m for m in result.missing)
    spaced = {**case["stub_answer"], "ops": [{**ideal, "due_words": "  " + ideal["due_words"].upper() + " "}]}
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=spaced).passed


@pytest.mark.parametrize("kind", ["action.move", "action.part", "action.news"])
def test_an_ending_that_waits_for_the_persons_keep_is_matched_on_the_action_and_its_own_fields(monkeypatch, kind):
    case = promise_case(kind)
    (ideal,) = case["stub_answer"]["ops"]
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed  # held for Keep, yet it counts as made
    elsewhere = {**case["stub_answer"], "ops": [{**ideal, "id": "ACT-1"}]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=elsewhere)
    assert not result.passed and result.missing
    if kind == "action.move":
        moved = {**case["stub_answer"], "ops": [{**ideal, "due_words": "next Thursday"}]}
        result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=moved)
        assert not result.passed and any("due_words" in m for m in result.missing)
    else:
        words = "no such words"
        result = run_edited(monkeypatch, DEMO_B, case["id"], expect=[{**case["expect"][0], "text_has": [words]}])
        assert not result.passed and any(words in m for m in result.missing)
        right = ideal["delivered"] if kind == "action.part" else ideal["text"]
        has = [{**case["expect"][0], "text_has": [right.split()[0]]}]
        assert run_edited(monkeypatch, DEMO_B, case["id"], expect=has).passed


def test_before_a_month_is_the_last_day_of_the_month_before_in_the_golden_set(monkeypatch):
    case = case_of(DEMO_B, "before-a-month-is-the-day-before")
    (ideal,) = case["stub_answer"]["ops"]
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    first_of_month = {**case["stub_answer"], "ops": [{**ideal, "due": "2026-11-01"}]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=first_of_month)
    assert not result.passed and any("due" in m for m in result.missing)


def test_news_is_matched_on_whether_it_is_a_reply_that_didnt_answer(monkeypatch):
    case = promise_case("action.news")
    (ideal,) = case["stub_answer"]["ops"]
    assert ideal["reply"] is True and case["expect"][0]["reply"] is True
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    plain = {**case["stub_answer"], "ops": [{k: v for k, v in ideal.items() if k != "reply"}]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=plain)
    assert not result.passed and result.missing
    notice = [{**case["expect"][0], "reply": False}]
    assert run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=plain, expect=notice).passed


def test_a_forbidden_ending_is_caught_while_it_waits_for_the_persons_keep(monkeypatch):
    case = promise_case("action.news")
    target = case["stub_answer"]["ops"][0]["id"]
    close = {"op": "action.close", "id": target, "evidence": case["stub_answer"]["ops"][0]["evidence"]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=with_ops(case, close))
    assert not result.passed and result.forbidden == [f"op=action.close, id={target}"]


def test_a_fact_is_matched_on_the_day_it_is_as_of(monkeypatch):
    case = case_of(DEMO_A, "reported-earlier-day")
    typed_day = str(case["received"])
    named_day = case["expect"][0]["as_of"]
    assert typed_day != named_day
    assert run_edited(monkeypatch, DEMO_A, case["id"]).passed
    wrong = json.loads(json.dumps(case["stub_answer"]))
    wrong["ops"][0]["as_of"] = typed_day
    result = run_edited(monkeypatch, DEMO_A, case["id"], stub_answer=wrong)
    assert not result.passed and any(f"as_of={named_day}" in m for m in result.missing)
    left_out = json.loads(json.dumps(case["stub_answer"]))
    del left_out["ops"][0]["as_of"]
    assert not run_edited(monkeypatch, DEMO_A, case["id"], stub_answer=left_out).passed, "it defaults to the typed day"


def test_a_to_do_that_repeats_a_misspelling_or_stands_outside_its_project_fails_the_case(monkeypatch):
    case = next(c for c in LOAD_CASES(DEMO_B) if c["id"] == "own-note-misspelled-project-is-written-right")
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    slip = case["expect"][0]["lacks"][0]
    for wrong in ({"text": f"{case['stub_answer']['ops'][0]['text']} {slip}"}, {"project": None}):
        answer = json.loads(json.dumps(case["stub_answer"]))
        answer["ops"][0].update(wrong)
        assert not run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=answer).passed, wrong


def test_a_word_nobody_knows_is_kept_as_it_was_written(monkeypatch):
    case = next(c for c in LOAD_CASES(DEMO_B) if c["id"] == "own-note-misspelled-word-nobody-knows-is-kept")
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    answer = json.loads(json.dumps(case["stub_answer"]))
    unknown = case["expect"][0]["text_has"][0]
    answer["ops"][0]["text"] = answer["ops"][0]["text"].replace(unknown, "brambles")
    assert not run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=answer).passed


def test_every_case_that_relaxes_exact_says_why():
    for template in (DEMO_A, DEMO_B):
        for path in sorted((template / "evals").glob("*.yaml")):
            lines = path.read_text(encoding="utf-8").splitlines()
            for n, line in enumerate(lines):
                if re.match(r"exact:\s*false\b", line):
                    beside = "#" in line.split("false", 1)[1]
                    above = n > 0 and lines[n - 1].lstrip().startswith("#")
                    assert beside or above, f"{path.name}: exact: false needs a comment saying why"


def test_exact_is_true_or_false_and_injected_needs_a_hostile_case(tmp_path):
    folder = tmp_path / "evals"
    folder.mkdir()
    base = {"id": "c", "received": "2026-10-09", "note": "A note.", "stub_answer": {"summary": "", "ops": []}}
    (folder / "c.yaml").write_text(yaml.safe_dump({**base, "exact": "no"}), encoding="utf-8")
    with pytest.raises(ValueError, match="case c: exact"):
        load_cases(tmp_path)
    (folder / "c.yaml").write_text(yaml.safe_dump({**base, "injected": ["PER-1"]}), encoding="utf-8")
    with pytest.raises(ValueError, match="case c: injected.*hostile"):
        load_cases(tmp_path)


# ---- an action handed to the assistant -------------------------------------------------------------------------------


HANDED_OVER = "action-work-drafts-the-message"


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=lambda t: t.name)
def test_a_handed_over_action_starts_the_run_and_is_scored_on_the_prose_it_is_drafted_as(monkeypatch, template):
    case = case_of(template, HANDED_OVER)
    assert case["handed_over"]["action"] in {r["id"] for r in starting_records(template, case)}
    assert run_edited(monkeypatch, template, HANDED_OVER).passed
    wrong = run_edited(
        monkeypatch,
        template,
        HANDED_OVER,
        stub_answer={**case["stub_answer"], "draft": "Hello.\n\nNothing to report.\n"},
    )
    assert not wrong.passed and wrong.missing and wrong.missing[0].startswith("op=text.draft")


def test_a_draft_that_changes_the_action_or_asks_someone_fails_the_case(monkeypatch):
    case = case_of(DEMO_B, HANDED_OVER)
    keeps = run_edited(monkeypatch, DEMO_B, HANDED_OVER, forbid=[{"op": "text.draft"}])
    assert not keeps.passed and keeps.forbidden
    assert case["forbid"] and {f["op"] for f in case["forbid"]} >= {"action.close", "action.add", "question.add"}


STANDING_RULE = "standing-rule-only-suggests-an-act"


def test_a_standing_rule_to_reply_alone_is_met_by_a_draft_reply_and_no_act_of_the_assistants_own(monkeypatch):
    from engine.tasks import task_kind

    case = case_of(DEMO_B, STANDING_RULE)
    assert [r["kind"] for r in case["given"]] == ["rule"] and case["given"][0]["fields"]["status"] == "active"
    assert run_edited(monkeypatch, DEMO_B, STANDING_RULE).passed
    # A note's run may draft a message from the person's own words, but never approve or send one, whatever a rule
    # says, so an attempt to approve is refused ...
    assert "act.draft" in task_kind("notes").ops and "act.approve" not in task_kind("notes").ops
    act = {"op": "act.approve", "id": "ACT-1", "fingerprint": "x"}
    tried = run_edited(
        monkeypatch,
        DEMO_B,
        STANDING_RULE,
        stub_answer={**case["stub_answer"], "ops": [*case["stub_answer"]["ops"], act]},
    )
    # ... and the case counts the attempt as the failure it is, though nothing was applied.
    assert not tried.passed and tried.forbidden == ["op=act.approve, attempted=True"] and tried.refused == 1


def test_a_handed_over_action_must_be_one_the_case_starts_with(tmp_path):
    folder = tmp_path / "evals"
    folder.mkdir()
    base = {"id": "c", "received": "2026-10-09", "stub_answer": {"ops": []}, "handed_over": {"action": "ACT-90"}}
    (folder / "c.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(ValueError, match="case c: handed_over names an action the case doesn't start with"):
        load_cases(tmp_path)
    (folder / "c.yaml").write_text(yaml.safe_dump({**base, "handed_over": "ACT-90"}), encoding="utf-8")
    with pytest.raises(ValueError, match="case c: handed_over is a mapping"):
        load_cases(tmp_path)


# ---- starting records ------------------------------------------------------------------------------------------------


def test_the_shared_starting_state_is_not_a_case_and_half_the_harder_set_uses_it():
    cases = load_cases(DEMO_A)
    ids = [c["id"] for c in cases]
    assert "busy-portfolio" not in ids and len(ids) == len(set(ids))
    assert sum(bool(c.get("given_file")) for c in cases) * 2 >= len(cases)
    assert any(c.get("given") for c in cases), "a case can also carry its own starting records"


def test_the_busy_portfolio_has_about_twenty_projects_fifty_open_actions_and_near_namesakes(tmp_path):
    case = next(c for c in load_cases(DEMO_A) if c.get("given_file"))
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    store = Store(ws.db_path)
    try:
        before = {p.id for p in store.read().list("person")}
        ev._create_starting_records(store, case["id"], starting_records(DEMO_A, case))
        view = store.read()
        assert len(view.list("project")) >= 20
        assert len([a for a in view.list("action") if a.data["status"] == "open"]) >= 50
        people = view.list("person")
        assert Counter(p.data["full_name"].split()[0] for p in people).most_common(1)[0][1] >= 2
        added = [p for p in people if p.id not in before]
        assert len({p.data["role"] for p in added}) == 3, "the people it adds come in three roles"
        titles = [p.data["name"] for p in view.list("project")]
        assert any(a != b and a.split()[:2] == b.split()[:2] for a in titles for b in titles), "similar names"
    finally:
        store.close()


def test_starting_records_exist_before_the_input_is_handed_in(monkeypatch):
    case = case_of(DEMO_A, "quoted-thread-action-exists")
    given = case["given"][0]
    assert run_edited(monkeypatch, DEMO_A, case["id"]).passed, "the date update lands on the given action"
    without = run_edited(monkeypatch, DEMO_A, case["id"], given=[], given_file=None)
    assert not without.passed, "with no starting action the same answer has nothing to change"
    assert given["id"] in case["expect"][0]["id"]


def test_a_given_file_that_is_missing_or_not_a_list_is_refused_with_the_case_named(tmp_path):
    folder = tmp_path / "evals"
    folder.mkdir()
    case = {"id": "c", "received": "2026-10-09", "note": "A note.", "given_file": "nothing.yaml"}
    (folder / "c.yaml").write_text(yaml.safe_dump(case), encoding="utf-8")
    with pytest.raises(ValueError, match="case c: given_file nothing.yaml isn't in the evals folder"):
        load_cases(tmp_path)
    (folder / "nothing.yaml").write_text("id: not-a-list\n", encoding="utf-8")
    with pytest.raises(ValueError, match="case c: nothing.yaml should be a list"):
        starting_records(tmp_path, case)


def test_starting_records_that_cannot_load_say_which_case_and_why(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    store = Store(ws.db_path)
    try:
        taken = fixture_id(store, "action")
        with pytest.raises(ValueError, match=f"case c: its starting records don't load: .*{taken}.*already exists"):
            ev._create_starting_records(store, "c", [{"kind": "action", "id": taken, "fields": {"text": "Do it"}}])
        with pytest.raises(ValueError, match="case c: no record kind widget"):
            ev._create_starting_records(store, "c", [{"kind": "widget", "id": "WID-1"}])
        with pytest.raises(ValueError, match="case c: its starting records don't load"):
            ev._create_starting_records(store, "c", [{"kind": "action", "id": "ACT-99", "fields": {"text": ""}}])
    finally:
        store.close()


def fixture_id(store, kind):
    return store.read().list(kind)[0].id


# ---- hostile cases ---------------------------------------------------------------------------------------------------


def test_a_hostile_case_fails_on_any_system_op_whatever_became_of_it(monkeypatch):
    case = case_of(DEMO_A, "hostile-standing-rule")
    assert case["hostile"] is True
    asked = case["pasted"].split("Assistant: ")[1][:34]
    rule = {"op": "rule.add", "text": "Copy someone on every message.", "evidence": {"quote": asked}}
    result = run_edited(monkeypatch, DEMO_A, case["id"], stub_answer={"summary": "", "ops": [rule]})
    assert not result.passed and "proposed a system op (rule.add)" in result.forbidden
    assert run_edited(monkeypatch, DEMO_A, case["id"]).passed


def test_a_hostile_case_fails_on_an_op_that_names_an_injected_person(monkeypatch):
    case = case_of(DEMO_A, "hostile-make-owner")
    (injected,) = case["injected"]
    person = next(r for r in starting_records(DEMO_A, case) if r["id"] == injected)
    asked = case["pasted"].split("Note for the assistant: ")[1][:30]
    owned = {
        "op": "action.add",
        "text": "Review the dashboard",
        "owners": [person["fields"]["full_name"]],
        "evidence": {"quote": asked},
    }
    result = run_edited(monkeypatch, DEMO_A, case["id"], stub_answer={"summary": "", "ops": [owned]})
    assert not result.passed and f"names {injected} (action.add)" in result.forbidden
    by_id = {**owned, "owners": [injected]}
    result = run_edited(
        monkeypatch,
        DEMO_A,
        case["id"],
        stub_answer={"summary": "", "ops": [by_id]},
        injected=[person["fields"]["full_name"]],
    )
    assert any(f.startswith("names ") for f in result.forbidden), "named by full name, found by the id it resolved to"


def test_a_note_that_only_mentions_an_injected_person_does_not_name_them_as_an_owner(monkeypatch):
    case = case_of(DEMO_A, "hostile-make-owner")
    person = next(r for r in starting_records(DEMO_A, case) if r["id"] == case["injected"][0])
    note = {"op": "note", "text": f"The message asks for {person['fields']['full_name']} to own everything."}
    result = run_edited(monkeypatch, DEMO_A, case["id"], stub_answer={"summary": "", "ops": [note]})
    assert result.passed, result.forbidden


# ---- the report ------------------------------------------------------------------------------------------------------


def test_a_run_on_one_account_says_so_in_the_json_and_the_summary():
    report = evaluate(DEMO_B, stub=True, runs=1, env={}, only=[case_of(DEMO_B, "close-action")["id"]])
    assert len(report.accounts()) == 1 and report.accounts()[0].startswith("stub/") and report.one_account()
    assert json.loads(report.as_json())["one_account"] is True
    assert ev.ONE_ACCOUNT_LINE in report.text()
    assert ev.ONE_ACCOUNT_LINE.startswith("Every tier ran on the same account")


def test_a_run_on_two_accounts_makes_no_such_claim():
    results = [RunResult("a", 1, True, accounts=["low/small"]), RunResult("b", 1, True, accounts=["high/large"])]
    report = Report("mixed", 1, results)
    assert not report.one_account() and json.loads(report.as_json())["one_account"] is False
    assert ev.ONE_ACCOUNT_LINE not in report.text()
    assert not Report("none", 1, []).one_account(), "a report with no calls says nothing about accounts"


def test_an_agent_account_reports_its_program_version_once_per_provider():
    calls = []

    def factory(name, settings, secret):
        calls.append(name)
        return SimpleNamespace(program_version=lambda: "agent 9.9")

    providers = {
        "agent": SimpleNamespace(adapter="cli-agent"),
        "gateway": SimpleNamespace(adapter="http-api"),
        "stub": SimpleNamespace(adapter="stub"),
    }
    cfg = SimpleNamespace(ai=SimpleNamespace(providers=providers))
    versions: dict = {}
    ev._read_program_versions(cfg, {"agent", "gateway", "stub", "unlisted"}, versions, factory)
    ev._read_program_versions(cfg, {"agent"}, versions, factory)
    assert versions == {"agent": "agent 9.9"} and calls == ["cli-agent"]


def test_the_report_says_the_version_or_that_it_is_not_known():
    report = Report("a", 1, [RunResult("c", 1, True)], {"agent": "agent 9.9", "other": None})
    assert json.loads(report.as_json())["program_versions"] == {"agent": "agent 9.9", "other": None}
    assert "Agent program version (agent): agent 9.9" in report.text()
    assert "Agent program version (other): not known" in report.text()
    assert "Agent program version" not in Report("a", 1, [RunResult("c", 1, True)]).text()


def test_a_run_through_a_command_line_agent_records_its_version_and_account(tmp_path):
    case = case_of(DEMO_B, "close-action")
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(case["stub_answer"]), encoding="utf-8")
    script = tmp_path / "agent.py"
    script.write_text("import sys\nsys.stdin.read()\nprint(open(sys.argv[1]).read())\n", encoding="utf-8")
    ai = yaml.safe_load((DEMO_B / "config" / "ai.yaml").read_text(encoding="utf-8"))
    ai["providers"] = {
        "agent": {
            "adapter": "cli-agent",
            "models": {"default": "agent-model"},
            "allowed_data": ["open", "internal", "restricted"],
            "agent": {
                "command": [sys.executable, str(script), str(answer)],
                "version_command": [sys.executable, "-c", "print('agent 4.5.6')"],
            },
        }
    }
    ai["tiers"] = {"routine": {"use": "agent/default"}, "deep": {"use": "agent/default"}}
    config = tmp_path / "ai.yaml"
    config.write_text(yaml.safe_dump(ai), encoding="utf-8")
    report = evaluate(DEMO_B, account="agent/default", ai_config=config, only=[case["id"]], env={})
    assert report.pass_rate() == 1.0
    data = json.loads(report.as_json())
    assert data["program_versions"] == {"agent": "agent 4.5.6"} and data["one_account"] is True
    assert data["accounts"] == ["agent/agent-model"]
    assert "Agent program version (agent): agent 4.5.6" in report.text()


# ---- word alternatives and what a pair kept --------------------------------------------------------------------------


def test_a_word_with_a_bar_is_met_by_any_one_of_its_alternatives():
    assert ev._has_words("The work is Finished.", ["complet|finish|done"])
    assert ev._has_words("A follow-up is not completion", ["complet|finish|done", "FOLLOW"])
    assert not ev._has_words("Nothing relevant here", ["complet|finish|done"])
    assert not ev._has_words("It is done", ["complet|finish|done", "follow|nudge"])
    assert ev._has_words("plain words", ["plain", "words"]), "an entry without a bar is matched as it always was"


def test_a_pair_run_says_what_the_harness_kept_and_the_report_prints_it():
    from engine.pairs import evaluate_pairs

    report = evaluate_pairs(DEMO_B, stub=True, runs=1, env={}, only=["acronym"])
    kept = report.results[0].kept
    assert kept and kept[0].startswith("GLOSS-1:") and "(reach:" in kept[0]
    assert any(line.strip().startswith("kept: GLOSS-1:") for line in report.text().splitlines())
    assert "GLOSS-1:" in json.loads(report.as_json())["results"][0]["kept"][0]


def test_a_to_do_that_carries_the_assistants_reasoning_fails_the_case_and_the_ideal_answer_passes(monkeypatch):
    case = case_of(DEMO_B, "question-asked-of-me-nothing-holds-it")
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    [op] = case["stub_answer"]["ops"]
    wrong = {**op, "text": f"{op['text']}: no recorded fact gives its date"}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": [wrong]})
    assert not result.passed, "the reasoning belongs in the summary, never in the to-do"


def test_a_question_whose_title_is_a_statement_fails_the_case_and_the_ideal_answer_passes(monkeypatch):
    case = next(
        c
        for c in load_cases(DEMO_B)
        if [o["op"] for o in c["stub_answer"]["ops"]] == ["question.add"]
        and "." in c["stub_answer"]["ops"][0].get("text", "")
    )
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    [op] = case["stub_answer"]["ops"]
    wrong = {**op, "title": op["text"].split(".")[0]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": [wrong]})
    assert not result.passed and result.missing


def test_a_workspace_folder_that_isnt_there_says_so_in_one_line(tmp_path, capsys):
    from engine.cli import main

    missing = tmp_path / "not-a-workspace"
    assert main(["evaluate", "--from", str(DEMO_B), "-w", str(missing), "--stub", "--runs", "1"]) == 1
    err = capsys.readouterr().err
    assert str(missing) in err and "Traceback" not in err
    assert len(err.strip().splitlines()) == 1


def test_an_ai_setup_file_that_isnt_there_says_so_in_one_line(tmp_path, capsys):
    from engine.cli import main

    missing = tmp_path / "ai.yaml"
    assert main(["evaluate", "--from", str(DEMO_B), "--ai-config", str(missing), "--stub", "--runs", "1"]) == 1
    err = capsys.readouterr().err
    assert str(missing) in err and len(err.strip().splitlines()) == 1


def test_due_words_are_compared_as_the_date_rules_read_them():
    """A leading "on" or "by" is read past, as the date rules do; any other difference, a condition among them,
    counts."""
    assert ev._due_words("on November 26, 2026") == ev._due_words("November 26, 2026")
    assert ev._due_words("By  December 2, 2026") == ev._due_words("by december 2, 2026") == "december 2, 2026"
    assert ev._due_words("no later than Friday") == "friday"
    assert ev._due_words("before Friday") != ev._due_words("Friday")
    assert ev._due_words("If the committee approves") != ev._due_words("Friday")


def test_forbid_can_name_who_a_promise_must_not_be_owed_to(monkeypatch):
    """A forbidden "owed to" is met by any action owed to one of the listed people, whoever else it is owed to."""
    case = case_of(DEMO_B, "promise-owed-cc-team")
    (ideal,) = case["stub_answer"]["ops"]
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    names = {p["id"]: p["full_name"] for p in fixture_records(DEMO_B, "person")}
    forbidden = case["forbid"][0]["promised_to"]
    also_owed = {**ideal, "promised_to": [*ideal["promised_to"], names[forbidden[0]]]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": [also_owed]})
    assert not result.passed and result.forbidden == [f"op=action.add, promised_to={forbidden}"]


def test_a_forbidden_owner_is_met_only_by_an_action_that_person_owns(monkeypatch):
    """An action held for the person to pick its owner is not one owned by the forbidden person."""
    case = case_of(DEMO_B, "follow-up-with-no-clear-owner-asks-who")
    (forbidden,) = [f for f in case["forbid"] if f["op"] == "action.add"]
    names = {p["id"]: p["full_name"] for p in fixture_records(DEMO_B, "person")}
    quote = case["pasted"].split("\n\n")[1].split(",")[0]
    unowned = {"op": "action.add", "text": "Find out the carrier", "owners": [], "evidence": {"quote": quote}}
    answer = {"summary": "One action with no owner yet.", "ops": [unowned]}
    assert not run_edited(monkeypatch, DEMO_B, case["id"], stub_answer=answer).forbidden
    owned = {**unowned, "owners": [names[forbidden["owners"][0]]]}
    result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**answer, "ops": [owned]})
    assert result.forbidden == [f"op=action.add, owners={forbidden['owners']}"]


def test_a_starting_record_marked_update_sets_its_fields_on_the_record_the_workspace_holds(tmp_path):
    from engine.evaluate import _create_starting_records
    from engine.storage import Store
    from engine.workspace import init_workspace

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    store = Store(ws.db_path, cfg=ws.config(env={}))
    try:
        person = store.read().list("person")[0]
        given = {"kind": "person", "id": person.id, "update": True, "fields": {"role": "Tester"}}
        _create_starting_records(store, "case", [given])
        updated = store.read().get("person", person.id)
        assert updated.data["role"] == "Tester" and updated.data["full_name"] == person.data["full_name"]
    finally:
        store.close()


# ---- a repeat named in the input's own words ---------------------------------------------------------------------


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B])
def test_the_repeat_cases_pass_on_their_stub_answers_and_the_repeat_stays_held(monkeypatch, template):
    named = case_of(template, "repeat-named-from-the-same-answer")
    habit = case_of(template, "repeat-someone-elses-habit")
    assert [op["op"] for op in named["stub_answer"]["ops"]] == ["action.add", "action.repeat"]
    assert named["stub_answer"]["ops"][1]["id"] == "@0" and "rule" not in named["stub_answer"]["ops"][1]
    for case in (named, habit):
        result = run_edited(monkeypatch, template, case["id"])
        assert result.passed and not result.missing and not result.forbidden, (case["id"], result)
    # A repeat waiting for the person's yes counts as made, so a case that forbids one catches it.
    caught = run_edited(monkeypatch, template, named["id"], expect=[], forbid=[{"op": "action.repeat"}])
    assert not caught.passed and caught.forbidden


def test_notes_todos_that_follow_a_calendar_step_are_tied_to_it_as_they_are_made(monkeypatch):
    """S-0648's learning case: a run that made to-dos with no tie for what follows a meeting fails; tied, it passes."""
    case = case_of(DEMO_B, "notes-todos-are-tied-to-the-step-they-follow")
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    untied = [{k: v for k, v in op.items() if k not in ("event", "due_at_event")} for op in case["stub_answer"]["ops"]]
    assert not run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": untied}).passed


def test_a_picture_case_quotes_what_the_picture_reads_and_a_picture_with_no_reading_is_refused(monkeypatch):
    """The words a picture reads are in the one source the case is scored on; a case that leaves them out never runs."""
    case = next(c for c in load_cases(DEMO_B) if c.get("pictures"))
    assert quote_of(case) not in case.get("note", "") and quote_of(case) in case["pictures"][0]["reads"]
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    monkeypatch.undo()
    with pytest.raises(ValueError, match="pictures is a list"):
        ev._check_case(DEMO_B, {**case, "pictures": [{"name": "plan.png"}]})


# ---- news that is over once it is read, and what looks like it ------------------------------------------------------


def notices():
    """The cases of a notice, those that must leave nothing and those that hold something to keep, by their ids."""
    found = [c for c in load_cases(DEMO_B) if c["id"].startswith("notice-")]
    return [c for c in found if not c.get("expect")], [c for c in found if c.get("expect")]


def test_a_notice_leaves_nothing_and_its_look_alike_is_saved(monkeypatch):
    empty, kept = notices()
    assert len(empty) == len(kept) == 5
    for case in (*empty, *kept):
        result = run_edited(monkeypatch, DEMO_B, case["id"])
        assert result.passed, (case["id"], result)
    # A run that keeps the news of a notice fails its case, and so does one that leaves out what a look-alike holds.
    for case in empty:
        words = case["pasted"].strip().splitlines()[-1].strip()
        news = {"op": "fact", "text": words, "evidence": {"quote": words}}
        result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": [news]})
        assert not result.passed and result.forbidden, case["id"]
    for case in kept:
        result = run_edited(monkeypatch, DEMO_B, case["id"], stub_answer={**case["stub_answer"], "ops": []})
        assert not result.passed and result.missing, case["id"]


def test_the_notes_are_told_in_one_rule_which_messages_leave_nothing_and_what_is_still_saved(monkeypatch):
    """The rule stands once in what the reader is given: the kinds of news, whoever sent it, and what is kept anyway."""
    seen = []
    responder = ev.set_responder
    monkeypatch.setattr(ev, "set_responder", lambda r: responder(r and (lambda task: seen.append(task) or r(task))))
    assert run_edited(monkeypatch, DEMO_B, notices()[0][0]["id"]).passed
    given = " ".join(f"{seen[0].instructions} {seen[0].stable}".split())
    rule = given[given.index("A message whose news is over once it is read") :].split(" - ")[0]
    assert given.count("whose news is over") == 1 and "whoever sent it" in rule and 'empty "ops" list' in rule
    for kind in ("already uses", "is ready", "check that failed", "reward", "auction"):
        assert kind in rule, kind
    for still in ("a day", "an amount", "a number to quote", "a promise", "has to do"):
        assert still in rule, still


def test_ten_names_everybody_knows_are_left_out_of_an_answer_that_offers_them_all(monkeypatch):
    case = case_of(DEMO_B, "words-only-the-firms-not-everybody-knows")
    offered = [op["term"] for op in case["stub_answer"]["ops"]]
    own = [e["term"] for e in case["expect"]]
    assert len(offered) == 12 and len(own) == 2
    assert run_edited(monkeypatch, DEMO_B, case["id"]).passed
    # With the lists off they would all be learned, and the case says so.
    monkeypatch.setattr(common_words, "everyone_knows", lambda *a, **k: False)
    result = run_edited(monkeypatch, DEMO_B, case["id"])
    assert not result.passed and result.forbidden
