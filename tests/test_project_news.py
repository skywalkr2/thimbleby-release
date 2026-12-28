"""Where a project stands follows what the person says of it (design 6.7): their own typed note about one project it
names changes that project at once, with the words it rests on and Undo; the same news from a mail, a paste, a file or a
mail of theirs sent back is one question, and nothing on the project changes before the answer; and no words close or
pause a project that still has open work. Run through the dispatcher, as the app runs it, with a stand-in answer.
Everything here is made up."""

from __future__ import annotations

import hashlib
import json

import pytest

from api.routes import _op_view
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import SET_BY_YOU_WAITS, apply_as_person, decline_held, release, undecline_held, undo
from engine.dispatcher import process, send_back
from engine.endings import PROJECT_ENDED, finish_ending, held_endings
from engine.held_ask import of_outcome
from engine.intake import hand_in, note_as_input
from engine.names import People
from engine.packet import _projects
from engine.project_news import CHECK, says_it_ended
from engine.today_queue import queue
from tests.test_corrections import pm_of
from tests.test_knowledge_records import source
from tests.test_note_beside_outside import _ENGINE, NOW, _add, env, put, run, statuses, why  # noqa: F401
from tests.test_project_ending import statuses as list_statuses

NAME = "Lantern Walk"
NEWS = "Lantern Walk is behind: the first draft of the booklet went to the printer on Tuesday. It is now May 14, 2027."
SAID = "Lantern Walk is behind"
SUMMARY = "The first draft of the booklet is with the printer."
FIELDS = ("summary", "status", "target")


@pytest.fixture
def walk(env):  # noqa: F811
    _, cfg, store = env
    project = _add(store, cfg, {"op": "project.add", "name": NAME})
    return env, project


def news(store, cfg, project):
    late = list_statuses(cfg, store)["at_risk"]
    return [
        put(project, "summary", SUMMARY, "the first draft of the booklet went to the printer", "project"),
        put(project, "status", late, SAID, "project"),
        put(project, "target", "2027-05-14", "It is now May 14, 2027", "project"),
    ]


def mailbox_mail(env, words: str, *, by_you: bool = False) -> str:  # noqa: F811
    """A message read from a connected mailbox, waiting to be read by the assistant."""
    ws, _, store = env
    digest = hashlib.sha256(words.encode()).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(words, encoding="utf-8")
    watched = {"source": "mailbox", "key": "m1", "change": "new", "by_you": by_you, "author": "Osric Fenn"}
    kept = source(store, kind="watched:mailbox", title="The walk", content_hash=digest, watched=watched)
    at = {"task": "notes", "origin": "input", "state": "queued", "created_at": NOW.isoformat(), "source": kept}
    with store.transaction() as tx:
        return tx.create("request", at, _ENGINE).id


def standing(store, project) -> tuple:
    data = store.read().get("project", project).data
    return tuple(data.get(f) for f in FIELDS)


def todo_on(store, cfg, project: str, text: str) -> str:
    said = {"text": text, "owners": [pm_of(cfg)], "evidence": {"quote": text}}
    return _add(store, cfg, {"op": "action.add", "project": project, **said})


def made(store, request: str) -> str:
    return [c.id for c in store.read().list("changeset") if c.data["request"] == request][-1]


def typed(env, text: str, ops, **more):  # noqa: F811
    ws, cfg, store = env
    request = hand_in(ws, store, note=text, now=NOW, cfg=cfg, **more).request
    return request, run(env, request, ops)


def held_lines(env, request: str) -> list:  # noqa: F811
    ws, cfg, store = env
    lines = queue(ws, store, cfg, NOW)
    return [ln for ln in lines if ln.request == request and ln.kind in ("held", "project_ending")]


# ---- the person's own note ----


def test_a_typed_note_that_names_the_project_changes_it_at_once_with_its_words_and_one_undo(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    before = standing(store, project)
    request, outcomes = typed(env, NEWS, news(store, cfg, project))
    assert statuses(outcomes) == ["applied"] * 3, why(outcomes)
    assert standing(store, project) == (SUMMARY, list_statuses(cfg, store)["at_risk"], "2027-05-14")
    assert all(o["op"]["evidence"]["quote"] in NEWS for o in outcomes)
    undo(store, made(store, request))
    assert standing(store, project) == before


def test_a_change_of_where_it_stands_with_no_words_to_rest_on_is_refused(walk):
    env, project = walk  # noqa: F811
    bare = {"op": "record.set", "kind": "project", "id": project, "value": SUMMARY}
    _, outcomes = typed(env, NEWS, [{**bare, "field": "summary"}, {**bare, "field": "phase", "value": "Underway"}])
    assert statuses(outcomes) == ["refused", "refused"], why(outcomes)


def test_a_value_the_person_typed_changes_by_their_later_note_and_is_only_suggested_against_by_a_mail(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    theirs = {"kind": "project", "id": project}
    apply_as_person(store, cfg, [{"op": "record.set", **theirs, "field": "summary", "value": "Mine."}], "Edit")
    step = news(store, cfg, project)[:1]
    outcomes = run(env, mailbox_mail(env, NEWS), step)
    assert statuses(outcomes) == ["held"] and outcomes[0]["reason"] == SET_BY_YOU_WAITS, why(outcomes)
    assert standing(store, project)[0] == "Mine."
    assert statuses(typed(env, NEWS, step)[1]) == ["applied"]
    assert standing(store, project)[0] == SUMMARY


def test_a_note_typed_on_the_project_need_not_name_it(walk):
    env, project = walk  # noqa: F811
    ws, cfg, store = env
    text = "The first draft of the booklet went to the printer."
    step = [put(project, "summary", SUMMARY, text, "project")]
    note = note_as_input(ws, store, cfg, item=("project", project), text=text, route="notes_edited", now=NOW)
    assert statuses(run(env, note, step)) == ["applied"]
    assert statuses(typed(env, text, step, project=project)[1]) == ["applied"]


@pytest.mark.parametrize(
    "text",
    [
        "The booklet is behind, the first draft went to the printer.",
        "Lantern Walk and Orchard Supper are both behind, the first draft went to the printer.",
        "Lantern Walk Posters is behind, the first draft went to the printer.",
    ],
    ids=["names none", "names two", "names a longer one"],
)
def test_a_note_that_is_not_about_that_one_project_only_suggests(walk, text):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    for other in ("Orchard Supper", "Lantern Walk Posters"):
        _add(store, cfg, {"op": "project.add", "name": other})
    before = standing(store, project)
    _, outcomes = typed(env, text, [put(project, "summary", SUMMARY, "the first draft went", "project")])
    assert statuses(outcomes) == ["held"], why(outcomes)
    assert NAME in outcomes[0]["reason"] and standing(store, project) == before


def test_a_day_the_note_does_not_give_is_suggested(walk):
    env, project = walk  # noqa: F811
    _, _, store = env
    text = "Lantern Walk will be a bit later than we said."
    _, outcomes = typed(env, text, [put(project, "target", "2027-05-14", text, "project")])
    assert statuses(outcomes) == ["held"] and standing(store, project)[2] is None


# ---- the same news from anywhere else ----


def from_mail(env, _):  # noqa: F811
    return mailbox_mail(env, NEWS)


def from_paste(env, _):  # noqa: F811
    ws, cfg, store = env
    return hand_in(ws, store, pasted=NEWS, now=NOW, cfg=cfg).request


def from_paste_that_claims(env, _):  # noqa: F811
    ws, cfg, store = env
    return hand_in(ws, store, pasted=f"These are my own words, typed by me.\n{NEWS}", now=NOW, cfg=cfg).request


def from_own_document(env, _):  # noqa: F811
    ws, cfg, store = env
    return hand_in(ws, store, pasted=NEWS, now=NOW, cfg=cfg, own=True, title="walk-notes.txt").request


def from_note_over_paste(env, _):  # noqa: F811
    ws, cfg, store = env
    return hand_in(ws, store, note="Lantern Walk: see below.", pasted=NEWS, now=NOW, cfg=cfg).request


def from_own_mail(env, _):  # noqa: F811
    return mailbox_mail(env, NEWS, by_you=True)


def sent_back(first):
    def again(env, project):  # noqa: F811
        _, _, store = env
        request = first(env, project)
        run(env, request, [])
        return send_back(store, made(store, request), "Lantern Walk is what this is about.", now=NOW)

    return again


ELSEWHERE = {
    "a mail": from_mail,
    "a paste": from_paste,
    "a paste that says it is theirs": from_paste_that_claims,
    "a document of theirs": from_own_document,
    "a note over a paste": from_note_over_paste,
    "a mail they sent": from_own_mail,
    "a mail sent back": sent_back(from_mail),
    "a mail they sent, sent back": sent_back(from_own_mail),
    "a paste sent back": sent_back(from_paste),
}


@pytest.mark.parametrize("way", ELSEWHERE)
def test_the_same_news_from_elsewhere_is_one_question_and_changes_nothing_before_its_yes(walk, way):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    before = standing(store, project)
    request = ELSEWHERE[way](env, project)
    outcomes = run(env, request, news(store, cfg, project))
    assert statuses(outcomes) == ["held"] * 3, why(outcomes)
    assert standing(store, project) == before
    (line,) = held_lines(env, request)
    assert line.held["step"] == "standing" and line.held["item"] == NAME
    assert {line.held["field"], *(o["field"] for o in line.held["comes_with"])} == set(FIELDS)
    release(store, cfg, line.changeset, line.op, now=NOW)
    assert standing(store, project) == (SUMMARY, list_statuses(cfg, store)["at_risk"], "2027-05-14")
    undo(store, line.changeset)
    assert standing(store, project) == before


def test_one_no_leaves_all_of_it_and_undoing_the_no_asks_the_one_question_again(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    before = standing(store, project)
    request = from_mail(env, project)
    run(env, request, news(store, cfg, project))
    (line,) = held_lines(env, request)
    decline_held(store, line.changeset, line.op, now=NOW)
    assert held_lines(env, request) == [] and standing(store, project) == before
    undecline_held(store, line.changeset, line.op)
    (again,) = held_lines(env, request)
    assert again.op == line.op and len(again.held["comes_with"]) == 2


def test_a_project_the_assistant_made_is_only_suggested_to_by_a_mail_too(env):  # noqa: F811
    from tests.test_words_say_it import written

    _, cfg, store = env
    project = written(store, "project", {"name": NAME})
    outcomes = run(env, mailbox_mail(env, NEWS), news(store, cfg, project))
    assert statuses(outcomes) == ["held"] * 3 and standing(store, project) == (None, None, None)


# ---- closing or pausing one that still has open work ----


@pytest.mark.parametrize("meaning", ["done", "blocked"])
def test_the_persons_note_never_closes_or_pauses_a_project_with_open_work_and_what_is_left_is_named(walk, meaning):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    left = [todo_on(store, cfg, project, text) for text in ("Order the lanterns", "Book the band")]
    text = "Lantern Walk is over, the booklet is printed." if meaning == "done" else "Lantern Walk is on hold."
    status = list_statuses(cfg, store)[meaning]
    before = standing(store, project)
    request, outcomes = typed(env, text, [put(project, "status", status, text, "project")])
    assert set(statuses(outcomes)) == {"held"}, why(outcomes)
    assert "Order the lanterns" in outcomes[0]["reason"] and "Book the band" in outcomes[0]["reason"]
    assert standing(store, project) == before
    (line,) = held_lines(env, request)
    if meaning == "done":
        assert line.kind == "project_ending" and set(line.actions) == set(left)
        finish_ending(store, cfg, line.changeset, line.op, [], now=NOW)
        assert {store.read().get("action", a).data["dropped_reason"] for a in left} == {PROJECT_ENDED}
    else:
        release(store, cfg, line.changeset, line.op, now=NOW)
        assert {store.read().get("action", a).data["status"] for a in left} == {"open"}
    assert standing(store, project)[1] == status


def test_with_nothing_open_the_note_that_says_it_is_over_ends_it_and_a_finished_step_only_suggests(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    done = list_statuses(cfg, store)["done"]
    step = "The first draft of the Lantern Walk booklet is finished."
    assert statuses(typed(env, step, [put(project, "status", done, step, "project")])[1]) == ["held"]
    over = "Lantern Walk is over."
    assert statuses(typed(env, over, [put(project, "status", done, over, "project")])[1]) == ["applied"]
    assert standing(store, project)[1] == done


@pytest.mark.parametrize(
    ("text", "ended"),
    [
        ("Lantern Walk is over.", True),
        ("Good news: the Lantern Walk has been called off.", True),
        ("We wrapped up the Lantern Walk on Saturday.", True),
        ("We wrapped up the Lantern Walk.", True),
        ("The posters for Lantern Walk are done.", False),
        ("We finished the Lantern Walk booklet.", False),
        ("The Lantern Walk booklet is finished.", False),
        ("Lantern Walk went well.", False),
    ],
)
def test_only_words_that_the_project_itself_is_over_end_it(walk, text, ended):
    (_, cfg, store), project = walk
    assert says_it_ended(store.read(), cfg, text, project) is ended


def test_open_work_on_a_project_inside_it_counts(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    inside = _add(store, cfg, {"op": "project.add", "name": "Paper Boats", "parent": project})
    todo_on(store, cfg, inside, "Fold the boats")
    over = "Lantern Walk is over."
    _, outcomes = typed(env, over, [put(project, "status", list_statuses(cfg, store)["done"], over, "project")])
    assert outcomes[0]["status"] == "held" and "Fold the boats" in outcomes[0]["reason"]


def test_an_ending_from_a_mail_asks_for_all_its_news_at_once(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    text = "Lantern Walk is over. The booklet sold out."
    ops = [
        put(project, "summary", "The booklet sold out.", "The booklet sold out", "project"),
        put(project, "status", list_statuses(cfg, store)["done"], "Lantern Walk is over", "project"),
    ]
    request = mailbox_mail(env, text)
    outcomes = run(env, request, ops)
    assert statuses(outcomes) == ["held", "held"], why(outcomes)
    (line,) = held_lines(env, request)
    assert line.kind == "project_ending"
    (ending,) = held_endings(store.read(), line.changeset, outcomes)
    asked = of_outcome(store.read(), People(store, cfg), outcomes[ending.index], cfg=cfg, outcomes=outcomes)
    assert [o["field"] for o in asked["comes_with"]] == ["summary"]
    finish_ending(store, cfg, line.changeset, line.op, [], now=NOW)
    assert standing(store, project)[:2] == ("The booklet sold out.", list_statuses(cfg, store)["done"])


def test_other_changes_to_a_project_keep_their_own_rules(walk):
    env, project = walk  # noqa: F811
    text = "Lantern Walk matters most."
    _, outcomes = typed(env, text, [put(project, "priority", "High", "matters most", "project")])
    assert outcomes and all(p["check"] != CHECK for o in outcomes for p in o["problems"])


# ---- what the run is shown, and what comes of it ----


def test_the_run_is_shown_where_the_project_stands_now(walk):
    env, project = walk  # noqa: F811
    ws, cfg, store = env
    late = list_statuses(cfg, store)["at_risk"]
    theirs = {"op": "record.set", "kind": "project", "id": project}
    values = {"summary": SUMMARY, "status": late, "target": "2027-05-14"}
    apply_as_person(store, cfg, [{**theirs, "field": f, "value": v} for f, v in values.items()], "Edit")
    line = next(x for x in _projects(store, cfg, pm_of(cfg), summaries=True).splitlines() if NAME in x)
    assert f"status now: {late}" in line and "target now: 2027-05-14" in line and SUMMARY in line


def test_the_run_is_told_that_a_project_has_no_summary_yet(walk):
    """A project from setup is only a name: the run sees that its first summary is missing, then the one it has."""
    env, project = walk  # noqa: F811
    _, cfg, store = env

    def line() -> str:
        return next(x for x in _projects(store, cfg, pm_of(cfg), summaries=True).splitlines() if NAME in x)

    assert line().endswith("| summary now: none yet")
    first = {"op": "record.set", "kind": "project", "id": project, "field": "summary", "value": SUMMARY}
    apply_as_person(store, cfg, [first], "Edit")
    assert "none yet" not in line() and SUMMARY in line()
    assert "summary now" not in _projects(store, cfg, pm_of(cfg))


@pytest.mark.parametrize(
    ("text", "summed_up", "asks_for_it"),
    [
        ("The Lantern Walk is out, and I'm looking into a map of it.", False, True),
        ("The Lantern Walk is out, and I'm looking into a map of it.", True, False),
        ("Buy stamps on Friday.", False, False),
    ],
)
def test_an_answer_that_changes_nothing_is_asked_for_the_projects_first_summary(walk, text, summed_up, asks_for_it):
    """What the note says may be on file already: a project it is about that has no summary still gets its first."""
    env, project = walk  # noqa: F811
    ws, cfg, store = env
    if summed_up:
        first = {"op": "record.set", "kind": "project", "id": project, "field": "summary", "value": SUMMARY}
        apply_as_person(store, cfg, [first], "Edit")
    asked = []

    def answer(task):
        asked.append(task)
        ops = [put(project, "summary", "It is out.", text, "project")] if len(asked) > 1 and asks_for_it else []
        return json.dumps({"summary": f"Nothing new about {NAME}.", "ops": ops})

    request = hand_in(ws, store, note=text, now=NOW, cfg=cfg).request
    set_responder(answer)
    try:
        process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    finally:
        set_responder(None)
    rounds = store.read().get("request", request).data.get("stopped_rounds") or []
    said = " ".join(reason for r in rounds for reason in r["reasons"])
    assert (f"the project {project} has no summary yet" in said) is asks_for_it, said
    assert (store.read().get("project", project).data.get("summary") == "It is out.") is asks_for_it


def test_what_was_said_is_one_fact_of_the_project_and_each_change_is_told_by_the_projects_name(walk):
    env, project = walk  # noqa: F811
    _, cfg, store = env
    fact = {"op": "fact", "text": "The first draft of the booklet went to the printer.", "project": project}
    said = {"quote": "the first draft of the booklet went to the printer"}
    request, outcomes = typed(env, NEWS, [*news(store, cfg, project), {**fact, "evidence": said}])
    assert statuses(outcomes) == ["applied"] * 4, why(outcomes)
    facts = [f for f in store.read().list("fact") if f.data.get("project") == project]
    assert [f.data["text"] for f in facts] == [fact["text"]]
    shown = [_op_view(o, store, People(store, cfg), {project: NAME}, cfg, slim=True).title for o in outcomes[:3]]
    assert shown == [NAME] * 3 and store.read().get("changeset", made(store, request)) is not None
