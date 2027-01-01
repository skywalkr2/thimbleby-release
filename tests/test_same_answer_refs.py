"""What a step makes can be named by the steps after it in the same answer (the #66 re-check, M-2), over the whole
family: every op that takes a project or person reference, with the referent made earlier in the same change. A new
project from an input is a question: work under it is made at once on no project and filed by the yes, and any other
step that names it waits with it. A new person the person writes to is added at once, so every step takes their id;
about one they never wrote to, a step that needs a name asks who that is, and one only about them goes with them.
Nothing is refused for naming it."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine import ops as op_models
from engine.applier import _on_trial, apply_as_person, release
from engine.names import People
from engine.next_steps import add_project
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_knowledge_records import apply, source
from tests.test_open_part import contact, dealt_with

NOTE = (
    "Met with Rowan Pike about the Winter Fair, which opens on March 14 at 10am. Rowan will send the crate sizes by "
    "Friday. Rowan is away from March 2. Rowan's email is rowan@example.com. Ask Rowan about the stall plan. "
    "Planning meetings every Tuesday. A stall is a booth at the fair."
)
FAIR, ROWAN = "Winter " + "Fair", "Rowan " + "Pike"
NEW_PROJECT = {"op": "project.add", "name": FAIR, "evidence": {"quote": "the Winter Fair"}}
NEW_PERSON = {"op": "person.add", "full_name": ROWAN}
PLAN = "https" + "://example.com/stall-plan"


def project_samples(me: str) -> dict[str, dict]:
    """A step of each kind that names the project made by step 0."""
    return {
        "note": {"op": "note", "text": "Planning for the fair has started.", "project": "$new:0"},
        "fact": {
            "op": "fact",
            "text": "The fair opens on March 14.",
            "project": "$new:0",
            "evidence": {"quote": "opens on March 14"},
        },
        "event.add": {
            "op": "event.add",
            "title": "The fair opens",
            "start": "2027-03-14T10:00:00+00:00",
            "project": "$new:0",
            "evidence": {"quote": "opens on March 14 at 10am"},
        },
        "series.add": {
            "op": "series.add",
            "title": "Fair planning",
            "repeats": "every Tuesday",
            "project": "$new:0",
            "evidence": {"quote": "Planning meetings every Tuesday"},
        },
        "action.add": {
            "op": "action.add",
            "text": "Send the crate sizes",
            "owners": [me],
            "project": "$new:0",
            "evidence": {"quote": "will send the crate sizes by Friday"},
        },
        "question.add": {
            "op": "question.add",
            "to": me,
            "title": "What is the stall plan?",
            "text": "What is the stall plan?",
            "project": "$new:0",
        },
        "record.log": {"op": "record.log", "project": "$new:0", "text": "Met about the fair."},
        "project.role": {
            "op": "project.role",
            "project": "$new:0",
            "person": me,
            "role": "run",
            "evidence": {"quote": "Met with Rowan Pike about the Winter Fair"},
        },
        "glossary.add": {
            "op": "glossary.add",
            "term": "stall",
            "meaning": "a booth at the fair",
            "text": "A stall is a booth at the fair.",
            "project": "$new:0",
        },
    }


def person_samples(open_action: str = "ACT-0") -> dict[str, dict]:
    """A step of each kind that names the person made by step 0: by name where the op takes names, else by "$new:0"."""
    return {
        "action.owners": {
            "op": "action.owners",
            "id": open_action,
            "owners": [ROWAN],
            "evidence": {"quote": "Rowan will send the crate sizes by Friday"},
        },
        "action.add": {
            "op": "action.add",
            "text": "Send the crate sizes",
            "owners": [ROWAN],
            "evidence": {"quote": "Rowan will send the crate sizes by Friday"},
        },
        "question.add": {
            "op": "question.add",
            "to": "$new:0",
            "title": "What is the stall plan?",
            "text": "What is the stall plan?",
            "links": [{"label": "The stall plan", "url": PLAN}],
            "asks_about": "design",
            "matters_for": "the fair's stall layout",
        },
        "person.contact": {
            "op": "person.contact",
            "person": "$new:0",
            "kind": "email",
            "value": "rowan@example.com",
            "evidence": {"quote": "rowan@example.com"},
        },
        "person.away": {
            "op": "person.away",
            "person": "$new:0",
            "start": "2027-03-02",
            "evidence": {"quote": "Rowan is away from March 2"},
        },
        "routing.add": {
            "op": "routing.add",
            "person": "$new:0",
            "topic": "crates",
            "text": "Rowan handles the crates.",
        },
    }


#: Ops with a project or person reference that no answer to an input names a new record with, and why.
NOT_FROM_AN_ANSWER = {
    "act.draft": "its recipients are a list of their own, tried below",
    "person.same": "it is the person's own word on two people on file",
    "area.reader": "it is the person's own choice on the page of an area on file",
    "file.add": "a file is the person's own upload, never an answer's step",
    "glossary.update": "it changes a term on file; a new project's terms are added with glossary.add",
    "event.guests": "it changes the guests of an entry on file, by the names an input gives",
    "question.move": "it moves a question on file to someone on file",
    "away.read": "it reads an away entry of a calendar on file",
    "person.offer": "the person's own choice on a person on file",
    "source.limit": "the person's own setting for a source on file",
    "source.widen": "the person's own setting for a source on file",
    "watch.accept_copy": "the person's own choice about a watched source on file",
    "person.forget": "forgetting is the person's own act on someone on file",
    "stage.move": "its reference is a stage's name, not a person",
    "list.rename": "its reference is a list's name, not a person",
}


def family(fields: tuple[str, ...]) -> set[str]:
    found = set()
    for model in vars(op_models).values():
        is_op = isinstance(model, type) and issubclass(model, op_models.OpModel) and "op" in model.model_fields
        if is_op and any(f in model.model_fields for f in fields):
            found.add(str(model.model_fields["op"].annotation).split("[", 1)[-1].strip("'\"]"))
    return found


def test_every_op_that_names_a_project_or_a_person_is_covered_or_excluded_with_its_reason():
    projects = family(("project",))
    people = family(("person", "owners", "people", "to", "from_person"))
    assert projects <= set(project_samples("PER-0")) | set(NOT_FROM_AN_ANSWER), projects - set(project_samples("PER-0"))
    assert people <= set(person_samples()) | {"project.role"} | set(NOT_FROM_AN_ANSWER), people - set(person_samples())


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


#: Steps that wait for a yes of their own whatever they name: a role on a project.
OWN_YES = {"project.role"}
#: Work made at once on no project while the project it names is a question.
MADE_AT_ONCE = {"note", "fact", "event.add", "action.add", "question.add"}


def came_in(store, cfg, cs_id: str) -> dict:
    """Say yes to step 0: step 1 comes in with it, unless it waits for a yes of its own, which is then given. Step 1 as
    it was applied."""
    add_project(store, cfg, cs_id, 0)
    step = store.read().get("changeset", cs_id).data["ops"][1]
    if step["op"]["op"] not in OWN_YES:
        assert step["status"] == "applied", (step["op"]["op"], step.get("reason"))
    elif step["status"] == "held":
        assert not (step.get("reason") or "").startswith("Comes in with"), step.get("reason")
        release(store, cfg, cs_id, 1)
        step = store.read().get("changeset", cs_id).data["ops"][1]
    return step


@pytest.mark.parametrize("kind", sorted(project_samples("PER-0")))
def test_a_step_that_names_a_new_project_is_made_or_waits_with_it_and_ends_up_on_it(env, kind):
    ws, cfg, store = env
    sample = project_samples(People(store, cfg).pm)[kind]
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": NOTE}
    cs, done = apply(store, cfg, [NEW_PROJECT, sample], **given)
    at_once = kind in MADE_AT_ONCE
    assert done == ["held", "applied" if at_once else "held"], (kind, done)
    step = came_in(store, cfg, cs)
    made = store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]
    assert step["status"] == "applied", (kind, step.get("reason"))
    assert "$new:" not in json.dumps(step["op"]), kind
    written = [store.read().get(r["kind"], r["id"]).data for r in step["records"]]
    assert made in json.dumps(written if at_once else step["op"]), kind


@pytest.mark.parametrize("kind", sorted(person_samples()))
def test_a_step_that_names_someone_added_in_the_same_answer_is_theirs(env, kind, monkeypatch):
    ws, cfg, store = env
    dealt_with(monkeypatch, contact(ROWAN, "rowan@example.com", to_them=2))
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": NOTE}
    open_action = next(a.id for a in store.read().list("action") if a.data["status"] == "open")
    cs, done = apply(store, cfg, [NEW_PERSON, person_samples(open_action)[kind]], **given)
    # Outside words that don't name the to-do only suggest who owes it now.
    assert done == ["applied", "held" if kind == "action.owners" else "applied"], (kind, done)
    if done[1] == "held":
        release(store, cfg, cs, 1)
    step = store.read().get("changeset", cs).data["ops"][1]
    made = store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]
    assert step["status"] == "applied", (kind, step.get("reason"))
    assert "$new:" not in json.dumps(step["op"]), kind
    # The step names the person by id, or by name where the op takes names: either way what it wrote is theirs.
    written = [store.read().get(r["kind"], r["id"]).data for r in step["records"] if r.get("kind") != "person"]
    assert made in json.dumps(step["op"]) or any(made in json.dumps(w) for w in written), (kind, written)


@pytest.mark.parametrize("kind", sorted(person_samples()))
def test_a_step_that_names_someone_not_added_asks_who_they_are_or_goes_with_them(env, kind):
    ws, cfg, store = env
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": NOTE}
    open_action = next(a.id for a in store.read().list("action") if a.data["status"] == "open")
    sample = json.loads(json.dumps(person_samples(open_action)[kind]).replace(ROWAN, "$new:0"))
    cs, done = apply(store, cfg, [NEW_PERSON, sample], **given)
    asks = {"action.add": "applied", "action.owners": "held", "question.add": "held"}
    assert done == ["undone", asks.get(kind, "undone")], (kind, done)
    question = store.read().get("changeset", cs).data["ops"][1]["question"]
    assert (question is not None) == (kind in asks)
    if question is not None:
        assert store.read().get("question", question).data["title"] == f"Who is “{ROWAN}”?"


@pytest.mark.parametrize(("kind", "left"), [("series.add", "undone"), ("event.add", "applied")])
def test_no_to_a_new_project_takes_what_waited_with_it_and_leaves_the_work_already_made(env, kind, left):
    from engine.applier import decline_held

    ws, cfg, store = env
    me = People(store, cfg).pm
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": NOTE}
    cs, _ = apply(store, cfg, [NEW_PROJECT, project_samples(me)[kind]], **given)
    decline_held(store, cs, 0)
    assert [o["status"] for o in store.read().get("changeset", cs).data["ops"]] == ["undone", left]


def test_someone_not_added_leaves_one_question_that_fills_all_that_waits_for_them(env):
    """The #67 re-check (N-9): what named a new person who wasn't added stayed waiting for ever. The to-do they would
    own is made, a question to them waits, and one "who is this?" covers both."""
    ws, cfg, store = env
    samples = person_samples()
    given = {"origin": "input", "trust": "untrusted", "source_id": source(store), "raw": NOTE}
    cs, done = apply(store, cfg, [NEW_PERSON, samples["action.add"], samples["question.add"]], **given)
    assert done == ["undone", "applied", "held"]
    ops = store.read().get("changeset", cs).data["ops"]
    asked = [q for q in store.read().list("question") if q.data["title"] == f"Who is “{ROWAN}”?"]
    assert [ops[1]["question"], ops[2]["question"]] == [asked[0].id] * 2 and len(asked) == 1
    who = next(p.id for p in store.read().list("person") if p.id != People(store, cfg).pm)
    release(store, cfg, cs, 1, person=who)
    ops = store.read().get("changeset", cs).data["ops"]
    assert [o["status"] for o in ops] == ["undone", "applied", "applied"], [(o["status"], o.get("reason")) for o in ops]
    action = store.read().get("action", ops[1]["records"][0]["id"]).data
    assert [o["person"] for o in action["owners"]] == [who] and action["status"] == "open"
    assert store.read().get("question", asked[0].id).data["status"] != "open"


def _sends(to: str) -> dict:
    return {
        "op": "act.draft",
        "channel": "copy",
        "target": {"kind": "message", "action": "send", "recipients": [{"person": to}]},
        "parts": {"subject": "The stall plan", "body": "Here is the plan."},
    }


def test_a_message_to_somebody_the_same_change_adds_comes_in_with_what_names_it(env):
    """S-3270: the trial run knows who an earlier step added, so a later step may name the message."""
    ws, cfg, store = env
    steps = [
        NEW_PERSON,
        _sends("$new:0"),
        {"op": "act.edit", "id": "$new:1", "read_version": 1, "parts": {"subject": "The plan", "body": "Here it is."}},
    ]
    made = apply_as_person(store, cfg, steps, "Write to somebody new")
    done = store.read().get("changeset", made).data["ops"]
    assert [step["status"] for step in done] == ["applied"] * 3, [step.get("reason") for step in done]
    (act,) = store.read().list("act")
    (added,) = [p for p in store.read().list("person") if p.data["full_name"] == ROWAN]
    assert [r["person"] for r in act.data["target"]["recipients"]] == [added.id]


def test_a_step_refused_for_an_earlier_one_gives_that_ones_own_reason(env):
    """S-3270"""
    ws, cfg, store = env
    twice = _sends("$new:0")
    twice["target"]["recipients"] *= 2
    edit = {"op": "act.edit", "id": "$new:1", "read_version": 1, "parts": {"body": "Hello."}}
    made, done = apply(store, cfg, [NEW_PERSON, twice, edit], actor="pm", confirmed=True)
    assert done[1:] == ["refused", "refused"]
    assert "a recipient is listed twice" in store.read().get("changeset", made).data["ops"][2]["reason"]


def test_who_a_trial_step_adds_is_known_to_that_trial_alone(env):
    """S-3270: a trial is rolled back, so nothing outside it may know somebody it added."""
    ws, cfg, store = env
    people = People(store, cfg)
    trial = _on_trial(SimpleNamespace(people=people), people)
    trial.people.add("PER-999999", {"full_name": ROWAN})
    assert trial.people.resolve(ROWAN).person == "PER-999999"
    assert people.resolve(ROWAN).person is None and "PER-999999" not in people.records
