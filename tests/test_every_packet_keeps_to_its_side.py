"""One place for the rule that work about one side never carries another side's words (S-2420; design 6.18, Part 12).

Every kind of work, the core's and an add-on's, is built here in a workspace whose sides all hold things worded alike: a
fact, a saved message, an open and a finished to-do, an answered question, a meeting, a file and a lesson, each with a
token of its own side. What was built for the job is then searched for the other sides' tokens. A kind of work that is
registered and not in `BUILDS` or `EVERY_SIDE` fails the first test, so a new one can't be added without saying which it
is. Tokens and ids come from `tests/trust_fixture.py`."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import yaml

from engine import conversation, mail_sorting, provenance, search, side_words, week_plan
from engine.ai.adapters.stub import set_responder
from engine.applier import apply_as_person
from engine.storage import Store
from engine.workspace import Workspace
from tests import trust_fixture as shared
from tests.test_draft_offer import go
from tests.test_draft_offer import read as read_with_an_offer
from tests.test_draft_offer import runs as offered_runs
from tests.test_side_needed import asked, drafts, hand, pick, run
from tests.test_trust_boundaries import (
    after_a_move,
    ask_scoped,
    build,
    guessing_fit,
    notes,
    prep,
    reading_arrival,
    text_of,
    tidying,
    work_on_action,
)
from tests.trust_fixture import JOB_TOKEN, TOKENS, make, other_tokens

base, four = shared.base, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
#: What every side's records say, so a search by these words meets all of them.
ALIKE = "lantern samples"
KEPT = {"origin": "person", "status": "active", "learned_at": NOW.isoformat(), "kept_at": NOW.isoformat()}
QUESTION = f"What about the {ALIKE}?"

ADD_ON = """
from engine.plugin_api import PacketParts, Part, Settings

class Config(Settings):
    pass

def packet(target, view, settings, note):
    found = view.search("lantern samples")
    known = view.knowledge("lantern samples")
    return PacketParts(
        stable=[known.stable],
        request=[known.per_input, *(Part(f"Found {r.id}", r.text, trusted=not r.untrusted) for r in found)],
    )

def register(registrar):
    registrar.task_kind(
        "p06/look", ops=("note",), label="Look", prompt="p06/look", playbook="p06/look", on="action", packet=packet
    )
"""


@pytest.fixture
def env(base, tmp_path):  # noqa: F811
    """A copy of the sides workspace with an add-on whose work searches and reads what was learned."""
    root = tmp_path / "ws"
    shutil.copytree(base, root)
    ws = Workspace(root)
    plugin = ws.root / "plugins" / "p06"
    for folder in ("prompts", "guidance"):
        (plugin / folder).mkdir(parents=True)
        (plugin / folder / "look.md").write_text("Look at what was found.", encoding="utf-8")
    manifest = {
        "name": "p06",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "Work that searches",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {"ai_task_kinds": ["p06/look"]},
    }
    (plugin / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    (plugin / "fixture.py").write_text(ADD_ON, encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p06"]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    assert store.plugins.active("p06"), store.plugins.status["p06"].reason
    yield ws, cfg, store
    store.close()
    set_responder(None)


def saved(
    f, words: str, project: str | None, *, sensitivity: str = "internal", trust: str = "untrusted", **more
) -> str:
    digest = hashlib.sha256(words.encode("utf-8")).hexdigest()
    f.ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (f.ws.sources_dir / f"{digest}.txt").write_text(words, encoding="utf-8")
    return make(
        f.store,
        "source",
        received_at="2026-10-18T09:00:00+00:00",
        kind="mail",
        title=words.splitlines()[0][:60],
        content_hash=digest,
        trust=trust,
        sensitivity=sensitivity,
        projects=[project] if project else [],
        **more,
    )


@pytest.fixture
def alike(four):  # noqa: F811
    """The four sides, each holding the same things in the same words with its own token."""
    f = four
    f.things = {}
    for side, token in TOKENS.items():
        project = f.ids[side]
        mine = {"owners": [{"person": f.me}], "project": project}
        words = f"The {ALIKE} budget is agreed"
        source = saved(
            f,
            f"{token} mail\n\n{token}: {words}.\n\n"
            f"Attached file: {side}.csv\n{token},1\nEnd of attached file: {side}.csv",
            project,
        )
        f.things[side] = SimpleNamespace(
            source=source,
            fact=make(
                f.store, "fact", text=f"{token} fact: {words}", project=project, trust="trusted", basis="person",
                evidence={"source": "note", "quote": words},
            ),
            action=make(f.store, "action", text=f"{token} to-do: check the {ALIKE}", **mine),
            done=make(f.store, "action", text=f"{token} finished: count the {ALIKE}", status="done", **mine),
            question=make(
                f.store, "question", to=f.held[side].person, title=f"{token}: are the {ALIKE} ready?",
                status="answered", answer=f"{token} yes", projects=[project],
            ),
            event=make(
                f.store, "event", title=f"{token} {ALIKE} review", start="2026-10-20", project=project, trust="trusted"
            ),
            note=make(f.store, "note", text=f"{token} note on the {ALIKE}", project=project),
            series=make(f.store, "series", title=f"{token} {ALIKE} round", project=project, trust="trusted"),
            person=f.held[side].person,
            organization=make(f.store, "organization", name=f"{token} supplies", side=project),
            team=make(f.store, "team", name=f"{token} crew", members=[f.held[side].person]),
            rule=make(f.store, "rule", name=f"filing-{side}", text=f"{token} rule: mail goes here", origin="person",
                      sender=f"someone@{side}.example.com", side=project),
            lesson=f.held[side].lesson,
            glossary_entry=make(f.store, "glossary_entry", term=f"{token} lantern", meaning="A lamp", text="A lamp",
                                project=project, **KEPT, kept_by=f.me),
        )  # fmt: skip
    return f


# ---- the work, one entry for each kind ----------------------------------------------------------------------------


def text(f, request: str) -> str:
    return text_of(build(f, request))


def talk_about(kind: str):
    """What is sent for a question on a record of a side."""

    def made(f, side: str) -> str:
        record = f.ids[side] if kind == "project" else getattr(f.things[side], kind)
        return text(f, conversation.say(f.store, kind, record, QUESTION))

    return made


def ask_on_a_side(f, side: str) -> str:
    request = make(
        f.store, "request", task="ask", note=f"{QUESTION} See {side}.csv and personal.csv and biza.csv.",
        side=f.ids[side], origin="pm", state="queued", created_at=NOW.isoformat(),
    )  # fmt: skip
    return text(f, request)


def monday_message(f, side: str) -> str:
    assert side == "job"  # it is written to whoever the person reports to, on the job
    make(f.store, "person", full_name="Lena Fictional", stance="report_to", sides=[f.ids[side]])
    return text(f, week_plan.ask_for_message(f.store, f.cfg, NOW))


def side_draft(f, side: str) -> str:
    pick(f, asked(f), f.ids[side])
    (queued,) = drafts(f)
    return text(f, queued.id)


def offer_draft(f, side: str) -> str:
    assert side == "job"  # the offer's fixture is a message on the job
    read_with_an_offer(f)
    go(f)
    (queued,) = offered_runs(f)
    return text(f, queued.id)


def sorting(f, side: str) -> str:
    header = mail_sorting.Header("k1", f"someone@{side}.example.com", f"The {ALIKE}", ())
    task, _ = mail_sorting.build_task(f.ws, f.cfg, [header], f.store.read(), frozenset([f.ids[side]]))
    return f"{task.stable}\n{task.request}\n{TOKENS[side]}"


def from_a_plugin(name: str):
    def made(f, side: str) -> str:
        request = make(
            f.store, "request", task=name, about={"kind": "action", "id": f.things[side].action}, origin="pm",
            state="queued", created_at=NOW.isoformat(),
        )  # fmt: skip
        return text(f, request)

    return made


def built(maker):
    return lambda f, side: text(f, maker(f, side))


#: The kinds of record a question is asked about, compared for equality with `conversation.KINDS`.
TALKED_ABOUT = (
    "action", "question", "person", "organization", "team", "project", "event", "series", "source", "fact", "note",
    "rule", "lesson", "glossary_entry",
)  # fmt: skip

#: Every kind of work about one side's item, by the name it is registered under, with each way it is started.

BUILDS = {
    "notes": {"a hand-in": built(notes)},
    "ask": {
        "Ask on a side": ask_on_a_side,
        "Ask on a side, with no words of its own": built(ask_scoped),
        **{f"a question on a {k}": talk_about(k) for k in TALKED_ABOUT},
    },
    "action-work": {"a to-do handed over": built(work_on_action)},
    "meeting-prep": {"a prep note": built(prep)},
    "follow-on": {"a move": built(after_a_move)},
    "read-arrival": {"a parcel": built(reading_arrival)},
    "guess-fit": {"a to-do that may fit": built(guessing_fit)},
    "tidy-facts": {"facts on file twice": built(tidying)},
    "monday-message": {"the Monday message": monday_message},
    "side-draft": {"a draft for the side picked": side_draft},
    "offer-draft": {"a draft that was offered": offer_draft},
    "sort-mail": {"a batch of mail": sorting},
    "p06/look": {"an add-on's work that searches": from_a_plugin("p06/look")},
}  # fmt: skip

#: Kinds of work that carry no one side's work, each with why. Nothing goes here because it leaks.
EVERY_SIDE = {
    "transcribe": "a voice note alone: the packet is the sound and holds no record",
    "read-image": "a picture alone: the packet is the picture and holds no record",
    "knowledge-person": "who the person deals with, on every side, for the person alone",
    "week-ahead": "the person's whole week, for the person alone",
    "monday-goals": "the person's whole week, for the person alone",
    "area-read": "only what is filed under Personal, whichever side is asked about",
    "learn-correction": "S-2262 holds which side a correction is on, and its own tests build this packet",
    "example/capture": "the example add-on's note, which goes through the hand-in's packet",
}


def test_every_kind_of_work_says_here_whether_it_keeps_to_a_side(alike):
    known = set(alike.store.plugins.tasks)
    assert known == set(BUILDS) | set(EVERY_SIDE), "a kind of work was added: build it in `BUILDS`"
    assert not set(BUILDS) & set(EVERY_SIDE)
    asked_on = {n.rsplit(" ", 1)[1] for n in BUILDS["ask"] if n.startswith("a question")}
    assert set(conversation.KINDS) == asked_on, "a kind a question can be asked on was added: add it to `TALKED_ABOUT`"


@pytest.mark.parametrize(
    ("kind", "way"), [(kind, way) for kind, ways in BUILDS.items() for way in ways], ids=lambda v: v.replace(" ", "-")
)
def test_work_about_the_job_holds_no_other_sides_words(alike, kind, way):
    sent = BUILDS[kind][way](alike, "job")
    assert JOB_TOKEN in sent
    assert not [t for t in other_tokens("job") if t in sent], f"{way} carried another side's words"


@pytest.mark.parametrize("side", [s for s in TOKENS if s != "job"])
def test_a_question_on_any_sides_to_do_holds_only_that_sides_words(alike, side):
    sent = talk_about("action")(alike, side)
    assert TOKENS[side] in sent and not [t for t in other_tokens(side) if t in sent]


def test_news_a_to_do_got_from_another_sides_message_is_left_out(alike):
    """A to-do's line gives what was heard about it; what another side's message said isn't given."""
    other = next(s for s in TOKENS if s != "job")
    theirs = saved(alike, f"The {TOKENS[other]} parcel is on its way.", alike.ids[other])
    ours = saved(alike, "The printer confirmed ticket 5512093.", alike.ids["job"])
    news = [
        {"on": "2026-10-17", "text": f"The {TOKENS[other]} parcel is on its way", "source": theirs},
        {"on": "2026-10-18", "text": "The printer confirmed ticket 5512093", "source": ours},
    ]
    make(
        alike.store, "action", text="Get the posters printed", project=alike.ids["job"], news=news,
        owners=[{"person": alike.cfg.workspace.user.person}],
    )  # fmt: skip
    sent = talk_about("action")(alike, "job")
    assert "Get the posters printed" in sent and "5512093" in sent
    assert TOKENS[other] not in sent


def about(alike, kind: str, record: str) -> str:
    return text(alike, conversation.say(alike.store, kind, record, QUESTION))


def on(sent: str) -> set[str]:
    return {side for side, token in TOKENS.items() if token in sent}


def test_a_question_on_someone_known_on_two_sides_reads_those_two(alike):
    both = [alike.ids["job"], alike.ids["biza"]]
    pat = make(alike.store, "person", full_name="Pat Twosides", sides=both, name_verified=True)
    assert on(about(alike, "person", pat)) == {"job", "biza"}


def test_a_question_on_a_record_that_is_truly_on_no_side_is_the_persons_own_look_at_everything(alike):
    stranger = make(alike.store, "person", full_name="Pat Nowhere", name_verified=True)
    assert on(about(alike, "person", stranger)) == set(TOKENS)
    assert on(about(alike, "team", make(alike.store, "team", name="Nobody yet"))) == set(TOKENS)
    assert on(about(alike, "lesson", alike.general)) == set(TOKENS)


def test_a_business_with_no_side_of_its_own_is_on_its_projects_sides_or_its_peoples(alike):
    linked = make(alike.store, "organization", name="Linked")
    make(alike.store, "project", name="A job project", parent=alike.ids["job"], organization=linked)
    assert on(about(alike, "organization", linked)) == {"job"}
    staffed = make(alike.store, "organization", name="Staffed")
    make(alike.store, "person", full_name="Pat Staff", sides=[alike.ids["bizb"]], org=staffed, name_verified=True)
    assert on(about(alike, "organization", staffed)) == {"bizb"}


def test_a_team_is_on_the_side_its_people_are_part_of_it_on(alike):
    """Someone known on two sides doesn't bring the other one in when the team's other people say which it is."""
    job, biza = alike.ids["job"], alike.ids["biza"]
    team = make(alike.store, "team", name="Bench")
    make(alike.store, "person", full_name="Pat One", sides=[job], team=team, name_verified=True)
    pat = make(alike.store, "person", full_name="Pat Two", sides=[job, biza], name_verified=True)
    with alike.store.transaction() as tx:
        held = tx.get("team", team)
        tx.update("team", team, {"members": [pat]}, shared._T, read_version=held.version)
    assert on(about(alike, "team", team)) == {"job"}


def test_a_rule_that_is_only_about_one_person_is_on_that_persons_side(alike):
    rule = make(
        alike.store, "rule", name="pat-only", text="Never chase Pat", origin="person",
        applies_to={"people": [alike.held["job"].person]},
    )  # fmt: skip
    assert on(about(alike, "rule", rule)) == {"job"}


def test_something_learned_while_talking_about_a_person_stays_on_that_persons_side(alike):
    job = alike.ids["job"]
    said = conversation.say(alike.store, "person", alike.held["job"].person, QUESTION)
    heard = {"request": said, "quote": "short"}
    lesson = make(alike.store, "lesson", text="Pat likes short mails", **KEPT, kept_by=alike.me, evidence=heard)
    view = alike.store.read()
    assert provenance.knowledge_sides(view, alike.cfg, view.get("lesson", lesson)) == frozenset([job])


def test_a_question_whose_record_was_deleted_since_keeps_to_its_side(alike):
    asked_on = alike.things["job"].organization
    request = conversation.say(alike.store, "organization", asked_on, QUESTION)
    with alike.store.transaction() as tx:
        tx.delete("organization", asked_on, shared._T, read_version=tx.get("organization", asked_on).version)
    data = alike.store.read().get("request", request).data
    assert provenance.search_sides(alike.store, alike.cfg, data) == frozenset([alike.ids["job"]])


def test_a_question_on_something_on_no_side_brings_in_no_sides_words(alike):
    loose = make(alike.store, "project", name="Loose top project")
    mine = make(alike.store, "action", text=f"Loose {ALIKE}", owners=[{"person": alike.me}], project=loose)
    sent = text(alike, conversation.say(alike.store, "action", mine, QUESTION))
    assert not [t for t in TOKENS.values() if t in sent]


def test_a_question_about_the_job_still_finds_the_jobs_own_older_things(alike):
    sent = talk_about("action")(alike, "job")
    things = alike.things["job"]
    assert things.fact in sent and f'source="{things.source}"' in sent


# ---- what a note on no side made, once it is on a side -------------------------------------------------------------

#: The person's own words, and the to-do, question and fact a run with every side in view worded with all of them.
SAID = f"Count the {ALIKE} again, choose who carries the {ALIKE}, and the {ALIKE} arrive in two boxes."


@pytest.fixture
def mixed(alike):
    """What a bare note made, worded by the assistant with every side's token, on the job since the person said so."""
    f, every = alike, " ".join(TOKENS.values())
    job = f.ids["job"]
    ops = [
        {"op": "action.add", "text": f"Count the {ALIKE} ({every})", "owners": ["me"], "project": job,
         "evidence": {"quote": f"Count the {ALIKE} again"}},
        {"op": "question.add", "to": "me", "kind": "decision", "asks_about": "decision", "project": job,
         "title": f"Who carries the {ALIKE}? {every}", "text": every,
         "would_change": {"what": "setting", "setting": "ui.today.stale_after_days"}},
        {"op": "fact", "text": f"The {ALIKE} arrive in two boxes, {every}", "project": job,
         "evidence": {"quote": f"the {ALIKE} arrive in two boxes"}},
    ]  # fmt: skip
    f.asked = hand(f, SAID)
    run(f, f.asked, lambda task: json.dumps({"summary": "Filed three things.", "ops": ops}))
    pick(f, f.asked, job)
    view = f.store.read()
    f.made = {k: next(r for r in view.list(k) if all(t in str(r.data) for t in TOKENS.values())) for k in MADE}
    assert all(provenance.sides_of_data(view, f.cfg, r.data) == {job} for r in f.made.values())
    return f


MADE = ("action", "question", "fact")


@pytest.mark.parametrize(
    ("kind", "way"), [(kind, way) for kind, ways in BUILDS.items() for way in ways], ids=lambda v: v.replace(" ", "-")
)
def test_work_about_the_job_shows_what_a_bare_note_made_in_the_persons_words(mixed, kind, way):
    sent = BUILDS[kind][way](mixed, "job")
    assert not [t for t in other_tokens("job") if t in sent], f"{way} carried words written with every side in view"


@pytest.mark.parametrize("kind", MADE)
def test_a_question_on_what_a_bare_note_made_reads_the_persons_words_for_it(mixed, kind):
    sent = about(mixed, kind, mixed.made[kind].id)
    assert ALIKE in sent and mixed.made[kind].id in sent
    assert not [t for t in other_tokens("job") if t in sent]


def test_a_search_on_one_side_gives_the_persons_words_and_one_on_every_side_gives_what_was_written(mixed):
    query = search.Query(words=ALIKE, kinds=("facts", "records"))
    looks = {"job": frozenset([mixed.ids["job"]]), "every": None}
    found = {
        name: {h.id: h.text for h in search.search(mixed.ws, mixed.store, query, limit=100, sides=sides)}
        for name, sides in looks.items()
    }
    for record in mixed.made.values():
        assert on(found["job"][record.id]) == set() and ALIKE in found["job"][record.id]
        assert on(found["every"][record.id]) == set(TOKENS)


def test_the_persons_own_screens_and_what_is_stored_keep_what_was_written(mixed):
    todo = mixed.made["action"]
    about(mixed, "action", todo.id)
    assert mixed.store.read().get("action", todo.id).data == todo.data
    with mixed.store.read_scope():
        before = mixed.store.read().get("action", todo.id).data["text"]
        with side_words.shown_to(mixed.store, frozenset([mixed.ids["job"]])):
            assert on(mixed.store.read().get("action", todo.id).data["text"]) == set()
            with mixed.store.transaction() as tx:  # a write inside sees and keeps the record as it is
                assert tx.get("action", todo.id).data["text"] == before
        assert mixed.store.read().get("action", todo.id).data["text"] == before


def test_words_the_person_wrote_on_it_since_are_shown_as_they_are(mixed):
    todo = mixed.made["action"]
    now = mixed.store.read().get("action", todo.id)
    where = {"kind": "action", "id": todo.id}
    edit = {"op": "record.edit", "record": where, "fields": {"text": "Weigh the lanterns"}, "read_version": now.version}
    apply_as_person(mixed.store, mixed.cfg, [edit], "Edited")
    sent = about(mixed, "action", todo.id)
    assert "Weigh the lanterns" in sent and not [t for t in other_tokens("job") if t in sent]


def test_words_written_with_only_this_side_in_view_are_shown_as_they_are(mixed):
    """A to-do from before there was a second side, or from a run that read nothing of another one, keeps its words."""
    request = mixed.store.read().get("request", mixed.asked)
    seen = {**request.data["provenance"], "sides": [mixed.ids["job"]], "unknown": False}
    with mixed.store.transaction() as tx:
        tx.update("request", request.id, {"provenance": seen}, shared._T, read_version=request.version)
    with side_words.shown_to(mixed.store, frozenset([mixed.ids["job"]])):
        assert mixed.store.read().get("action", mixed.made["action"].id).data == mixed.made["action"].data


# ---- the search itself --------------------------------------------------------------------------------------------


def test_a_search_has_to_say_which_sides_it_looks_on(alike):
    """A caller that leaves the sides out is stopped, so meaning every side is always written down."""
    with pytest.raises(TypeError, match="sides"):
        search.search(alike.ws, alike.store, search.Query(words=ALIKE), limit=5)
    with pytest.raises(TypeError, match="sides"):
        search.known_answer(alike.store, ALIKE, similarity=0.5)


def test_a_saved_input_counts_with_its_sides_level_as_well_as_its_own(alike):
    """Personal is more private than the message's own mark says, so a run allowed less is not given it."""
    query = search.Query(words=ALIKE, kinds=("inputs",))
    found = {h.id for h in search.search(alike.ws, alike.store, query, limit=20, level="internal", sides=None)}
    assert alike.things["job"].source in found and alike.things["personal"].source not in found
    every = {h.id for h in search.search(alike.ws, alike.store, query, limit=20, level="restricted", sides=None)}
    assert alike.things["personal"].source in every


def test_a_search_on_one_side_looks_each_project_up_once_however_much_is_on_it(alike, monkeypatch):
    """Which side a thing is on is asked for every saved mail and record, so it is worked out once for each project."""
    from engine import sides

    looked = []
    real = sides.top_of
    monkeypatch.setattr(sides, "top_of", lambda view, project: looked.append(project) or real(view, project))
    project = alike.ids["job"]
    for n in range(60):
        make(alike.store, "fact", text=f"Note {n} on the {ALIKE}", project=project, trust="trusted", basis="person",
             evidence={"source": "note", "quote": f"Note {n}"})  # fmt: skip
    query = search.Query(words=ALIKE, kinds=("facts", "records"))
    found = search.search(alike.ws, alike.store, query, limit=100, sides=frozenset([project]))
    assert len(found) > 60 and looked.count(project) <= 5
