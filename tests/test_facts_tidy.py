"""Facts on file that say the same thing are brought together once (design 6.19, S-3256): one look per workspace, made
by the assistant over the groups a plain rule finds, with one `fact.join` for each set that is one fact. Every source
goes with the one that stays, what named the others names it, and one Undo puts all of it back. Names and ids come from
the fixtures; the facts are made up and the AI is the stub."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from engine import dated_facts, facts_tidy, handled_work
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import Context, Inputs, apply_as_person, check, undo
from engine.dispatcher import process
from engine.names import People
from engine.ops import CHANGESET, NON_OVERWRITING_OPS, TIERS
from engine.storage import Store, WriteContext
from engine.tasks import NOT_FROM_NOTES, TASKS
from engine.worker import requeue_interrupted
from engine.workspace import init_workspace
from tests import test_sides as shared
from tests.conftest import DEMO_B, without_first_go
from tests.test_mail_sorting import CHARGES
from tests.test_sides import _PM, BUSINESS_ID, PERSONAL_ID

base, env = shared.base, shared.env

NOW = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
_RUN = WriteContext("assistant", "untrusted", "test")

CELLO = "Maud Orrin teaches cello at the music school on Park Lane."
CELLO_AGAIN = "Maud Orrin teaches the cello at the Park Lane music school."


@pytest.fixture(autouse=True)
def _ready(env):
    without_first_go(env[0].config_dir)
    yield
    set_responder(None)


def reopened(env):
    """The workspace with its settings as they are on disk now."""
    ws, _, store = env
    return ws, ws.config(env={}), store


def a_source(store, trust: str = "untrusted", key: str = "k") -> str:
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mailbox",
                "title": "A message",
                "content_hash": (key * 64)[:64],
                "trust": trust,
                "watched": {"source": "mail", "key": f"<{key}@example.com>", "change": "new"},
            },
            _PM,
        ).id


def on_file(store, text: str, project: str | None = PERSONAL_ID, *, by=_RUN, trust="untrusted", key="k", **more) -> str:
    """A fact as an earlier version kept it: from a message of its own, with the words that show it."""
    source = more.pop("source", None) or a_source(store, trust, key)
    data = {"text": text, "project": project, "source": source, "trust": trust, "basis": "said", **more}
    data.setdefault("evidence", {"quote": text, "source": source})
    with store.transaction() as tx:
        return tx.create("fact", data, by).id


def own(store, text: str, **more) -> str:
    return on_file(
        store, text, by=_PM, trust="trusted", basis="person", evidence={"quote": text, "source": "note"}, **more
    )


def join(store, stays: str, *goes: str) -> dict:
    view = store.read()
    return {
        "op": "fact.join",
        "stays": stays,
        "stays_version": view.get("fact", stays).version,
        "goes": [{"id": g, "read_version": view.get("fact", g).version} for g in goes],
    }


def by_hand(env, *ops: dict):
    _, cfg, store = env
    return apply_as_person(store, cfg, list(ops), "Joined")


def reason(env, op: dict) -> str:
    """Why the person's own join is refused."""
    _, cfg, store = env
    ctx = Context(store, cfg, People(store, cfg), ("fact.join",), Inputs(None, None, "", "", "trusted"), actor="pm")
    found = check(CHANGESET.validate_python({"ops": [op]}), ctx)
    assert found, "the join was let through"
    return f"{found[0].check}: {found[0].message}"


def answering(*bodies) -> list:
    """The stub gives these answers in turn (the last repeats) and records what it was asked."""
    asked: list = []
    queue = [b if isinstance(b, str) else json.dumps(b) for b in bodies]

    def responder(task):
        asked.append(task)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    set_responder(responder)
    return asked


def run(env, request: str):
    ws, cfg, store = reopened(env)
    return process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def looks(store) -> list:
    return store.read().find("request", {"task": facts_tidy.TASK})


def everything(store) -> dict:
    """What every record but the log of changes holds now."""
    view = store.read()
    kinds = ("fact", "action", "act", "note", "event", "kept_secret")
    return {(r.kind, r.id): r.data for kind in kinds for r in view.list(kind)}


# ---- who may make the step -------------------------------------------------------------------------------------------


def test_the_step_changes_data_and_belongs_to_the_one_look_alone():
    assert TIERS.get("fact.join", "data") == "data" and "fact.join" in NON_OVERWRITING_OPS
    assert [name for name, kind in TASKS.items() if "fact.join" in kind.ops] == [facts_tidy.TASK]
    assert "fact.join" in NOT_FROM_NOTES


def test_a_join_from_any_other_work_is_refused(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="m")
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {"task": "notes", "origin": "input", "state": "running", "created_at": NOW.isoformat()},
            _PM,
        ).id
    ctx = Context(store, cfg, People(store, cfg), ("fact.join",), Inputs(request, None, "", "", "untrusted"))
    (found,) = check(CHANGESET.validate_python({"ops": [join(store, first, again)]}), ctx)
    assert found.check == "targets" and "the one look" in found.message


def test_an_add_on_can_neither_give_its_task_the_step_nor_offer_it_from_an_action(tmp_path):
    from engine.actions import ACTION_CORE_OPS
    from tests import test_plugin_tasks as plugin

    assert "fact.join" not in ACTION_CORE_OPS
    ws = init_workspace(tmp_path / "add-on", template=DEMO_B, git=False)
    folder = ws.root / "plugins" / "p05"
    for part in ("prompts", "guidance"):
        (folder / part).mkdir(parents=True)
        (folder / part / "review.md").write_text("Review it.", encoding="utf-8")
    wanted = plugin.FIXTURE.replace('ops=("p05/add-finding",)', 'ops=("p05/add-finding", "fact.join")')
    (folder / "fixture.py").write_text(wanted, encoding="utf-8")
    manifest = {
        "name": "p05",
        "version": "0.1.0",
        "plugin_api": ">=0.3,<0.4",
        "description": "An add-on that wants the step",
        "entry": "fixture:register",
        "config_schema": "fixture:Config",
        "provides": {
            "record_types": ["p05/chapter", "p05/finding"],
            "ops": ["p05/add-chapter", "p05/add-finding"],
            "ai_task_kinds": ["p05/review", "p05/revise"],
        },
    }
    (folder / "plugin.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    settings = yaml.safe_load((ws.config_dir / "workspace.yaml").read_text(encoding="utf-8"))
    settings["plugins"]["enabled"] = [*settings["plugins"]["enabled"], "p05"]
    (ws.config_dir / "workspace.yaml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    store = Store(ws.db_path, cfg=ws.config(env={}))
    try:
        assert not store.plugins.active("p05") and "fact.join" in store.plugins.status["p05"].reason
    finally:
        store.close()


# ---- joining, and taking it back -------------------------------------------------------------------------------------


def test_the_sources_and_what_named_the_repeats_go_to_the_one_that_stays_and_undo_puts_all_of_it_back(env):
    _, cfg, store = env
    older = on_file(store, "Maud Orrin gives cello lessons somewhere in town.", key="o")
    first = on_file(store, CELLO, key="a")
    b_source = a_source(store, "trusted", "b")
    again = on_file(store, CELLO_AGAIN, trust="trusted", source=b_source, supersedes=older)
    c_source = a_source(store, "untrusted", "c")
    third = on_file(
        store,
        "At the Park Lane music school Maud Orrin teaches cello.",
        source=c_source,
        more_evidence=[{"quote": "Maud teaches there", "source": b_source}],
    )
    newer = on_file(store, "Maud Orrin stopped teaching cello.", key="n")
    with store.transaction() as tx:
        todo = tx.create(
            "action",
            {
                "text": "Answer Gideon",
                "owners": [{"person": cfg.workspace.user.person}],
                "project": PERSONAL_ID,
                "reply_from": [again, third],
            },
            _PM,
        ).id
        act = tx.create(
            "act",
            {"channel": "copy", "target": {"kind": "message"}, "facts": [third], "status": "draft"},
            _PM,
        ).id
    before = everything(store)
    done = by_hand(env, join(store, first, again, third))
    view = store.read()
    assert view.get("fact", again) is None and view.get("fact", third) is None
    kept = view.get("fact", first).data
    assert kept["text"] == CELLO and kept["trust"] == "untrusted", "a trusted source never makes the kept fact trusted"
    assert [(e["source"], e["quote"], e["trust"]) for e in kept["more_evidence"]] == [
        (b_source, CELLO_AGAIN, "trusted"),
        (c_source, "At the Park Lane music school Maud Orrin teaches cello.", "untrusted"),
        (b_source, "Maud teaches there", "trusted"),
    ]
    assert kept["supersedes"] == older
    assert view.get("action", todo).data["reply_from"] == [first]
    assert view.get("act", act).data["facts"] == [first]
    assert view.get("fact", newer) is not None
    assert not undo(store, done).skipped
    assert everything(store) == before


def test_a_newer_fact_that_replaced_a_repeat_keeps_pointing_at_a_fact_that_is_there(env):
    """A replaced fact is never joined, so what it is replaced by keeps its place."""
    store = env[2]
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    on_file(store, "Maud Orrin stopped teaching cello.", key="n", supersedes=again)
    assert "replaced" in reason(env, join(store, first, again))


def test_an_untrusted_source_never_makes_a_trusted_fact_less_trusted(env):
    store = env[2]
    first, again = on_file(store, CELLO, trust="trusted"), on_file(store, CELLO_AGAIN, key="b")
    by_hand(env, join(store, first, again))
    kept = store.read().get("fact", first).data
    assert kept["trust"] == "trusted" and [e["trust"] for e in kept["more_evidence"]] == ["untrusted"]


# ---- what is refused -------------------------------------------------------------------------------------------------


def test_a_fact_that_changed_since_it_was_read_refuses_the_whole_step(env):
    store = env[2]
    first, again, third = (on_file(store, CELLO, key=k) for k in "abc")
    op = join(store, first, again, third)
    with store.transaction() as tx:
        tx.update("fact", third, {"key": True}, _RUN, read_version=tx.get("fact", third).version)
    assert reason(env, op).startswith("record-changed")
    assert len([f for f in store.read().list("fact") if f.id in (first, again, third)]) == 3


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("The rent is due on May 4.", "The rent is due on May 5."),
        ("The rent is due on May 4, 2026.", "The rent is due on 4 May 2027."),
        ("The choir meets on Monday.", "The choir meets on Tuesday."),
        ("The choir meets at 7 pm.", "The choir meets at 7 am."),
        ("The hall costs $40 a night.", "The hall costs $45 a night."),
        ("The hall costs $40 a night.", "The hall costs a night."),
        ("Three chairs are broken.", "Two chairs are broken."),
        ("The workshop is at 12 Mill Road.", "The workshop is at 14 Mill Road."),
        ("Write to ana@shop.example about the bike.", "Write to gideon@shop.example about the bike."),
        ("The spare key is in box 7.", "The spare key is in the box."),
    ],
)
def test_facts_whose_day_number_amount_or_address_differs_are_never_joined_nor_put_to_the_assistant(env, one, other):
    _, cfg, store = env
    first, again = on_file(store, one), on_file(store, other, key="b")
    assert "differs" in reason(env, join(store, first, again))
    assert facts_tidy.groups(store, cfg) == []


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("The rent is due on May 4.", "The rent is due on 4 May 2026."),
        ("The rent is due on Monday, May 4.", "The rent is due May 4."),
        ("The choir meets at 7:00 pm.", "The choir meets at 7 pm."),
        ("There are 3 chairs broken.", "Three chairs are broken."),
        ("The hall costs $1,200 a year.", "The hall costs $1200 a year."),
    ],
)
def test_one_value_written_two_ways_is_no_difference(env, one, other):
    store = env[2]
    first, again = on_file(store, one), on_file(store, other, key="b")
    by_hand(env, join(store, first, again))
    assert store.read().get("fact", again) is None


def test_two_repeats_that_differ_from_each_other_are_not_joined_over_one_that_says_less(env):
    _, cfg, store = env
    first = on_file(store, "The rent is due on May 4.")
    one = on_file(store, "The rent is due on May 4, 2026.", key="b")
    other = on_file(store, "The rent is due on May 4, 2027.", key="c")
    assert "differs" in reason(env, join(store, first, one, other))
    assert [[f.id for f in g] for g in facts_tidy.groups(store, cfg)] == [[first, one]]


def test_facts_on_two_sides_or_two_projects_stay_apart(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO, PERSONAL_ID), on_file(store, CELLO, BUSINESS_ID, key="b")
    assert "different sides" in reason(env, join(store, first, again))
    assert facts_tidy.groups(store, cfg) == []


def test_a_fact_that_holds_a_kept_password_is_never_joined_nor_shown_to_the_assistant(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    with store.transaction() as tx:
        tx.create("kept_secret", {"name": "Door", "value": "plum-harbor", "stands_in": again}, _PM)
    assert "password or a code" in reason(env, join(store, first, again))
    assert facts_tidy.groups(store, cfg) == []


def test_facts_kept_with_different_records_or_reminders_stay_apart(env):
    _, cfg, store = env
    first = on_file(store, CELLO)
    about = on_file(store, CELLO, key="b", about=cfg.workspace.user.person)
    reminds = on_file(store, CELLO, key="c", remind_at="2026-12-01T09:00:00+00:00")
    guessed = on_file(store, CELLO, key="d", basis="inferred")
    for other in (about, reminds, guessed):
        assert reason(env, join(store, first, other)).startswith("targets")


# ---- which one stays -------------------------------------------------------------------------------------------------


def test_the_first_kept_stays_unless_one_is_the_persons(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    assert f"{first} is the one that stays" in reason(env, join(store, again, first))
    mine = own(store, "Maud Orrin teaches cello at the Park Lane music school", key="c")
    assert f"{mine} is the one that stays" in reason(env, join(store, first, again, mine))
    (group,) = facts_tidy.groups(store, cfg)
    assert [f.id for f in group] == [mine, first, again]


def test_a_fact_the_person_edited_is_theirs_and_undoing_something_makes_none_theirs(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    with store.transaction() as tx:
        tx.update("fact", again, {"key": True}, _PM, read_version=tx.get("fact", again).version)
    assert f"{again} is the one that stays" in reason(env, join(store, first, again))
    done = by_hand(env, join(store, again, first))
    undo(store, done)
    assert f"{again} is the one that stays" in reason(env, join(store, first, again)), "Undo is no word of theirs"


def test_two_of_the_persons_own_are_never_joined(env):
    _, cfg, store = env
    first, again = own(store, CELLO), own(store, CELLO_AGAIN, key="b")
    assert "both the person's own" in reason(env, join(store, first, again))
    assert facts_tidy.groups(store, cfg) == []


# ---- the one look ----------------------------------------------------------------------------------------------------


def test_with_nothing_likely_there_is_no_call_and_it_is_never_looked_at_again(env):
    _, cfg, store = env
    asked = answering({"summary": "x", "ops": []})
    on_file(store, CELLO)
    on_file(store, "Osric Pell mends clocks.", key="b")
    assert facts_tidy.queue(store, cfg, NOW) == []
    (kept,) = looks(store)
    assert kept.data["state"] == "done" and not asked
    on_file(store, CELLO_AGAIN, key="c")  # a later repeat is the business of the read that brings it
    assert facts_tidy.queue(store, cfg, NOW) == [] and len(looks(store)) == 1


def test_one_call_for_each_project_with_likely_repeats_and_none_for_the_others(env):
    _, cfg, store = env
    for project in (PERSONAL_ID, BUSINESS_ID):
        on_file(store, CELLO, project)
        on_file(store, CELLO_AGAIN, project, key="b")
    other = next(p.id for p in store.read().list("project") if p.id not in (PERSONAL_ID, BUSINESS_ID))
    on_file(store, CELLO, other)
    made = facts_tidy.queue(store, cfg, NOW)
    assert sorted(store.read().get("request", r).data["about"]["id"] for r in made) == sorted(
        [PERSONAL_ID, BUSINESS_ID]
    )


def test_the_packet_lists_the_groups_as_material_from_outside_and_nothing_of_another_side(env):
    _, cfg, store = env
    asked = answering({"summary": "x", "ops": []})
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    far = on_file(store, "Dana Lark signed the lease for the shop.", BUSINESS_ID, key="c")
    (request,) = facts_tidy.queue(store, cfg, NOW)
    run(env, request)
    (task,) = asked
    shown = task.request.split('<untrusted source="records">')[1]
    assert shown.index(f"[{first}] version 1") < shown.index(f"[{again}] version 1")
    assert far not in task.request and "Dana Lark" not in task.request


def test_what_was_joined_is_one_line_with_undo_on_its_own_side_and_nothing_waits(env):
    ws, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    before = everything(store)
    answering({"summary": "Joined two.", "ops": [join(store, first, again)]})
    (request,) = facts_tidy.queue(store, cfg, NOW)
    run(env, request)
    done = store.read().get("request", request).data
    assert (done["state"], done.get("waiting")) == ("done", None)
    assert store.read().get("fact", again) is None
    (row,) = [r for r in handled_work.results(ws, store, cfg, NOW) if r["id"] == request]
    assert row["steps"] == 1 and row["side"] == PERSONAL_ID
    assert [r for r in handled_work.results(ws, store, cfg, NOW, side=PERSONAL_ID) if r["id"] == request]
    assert not [r for r in handled_work.results(ws, store, cfg, NOW, side=BUSINESS_ID) if r["id"] == request]
    local = ws.config(env={}, flags={"server.base_path": "/"})
    app = create_app(ws, local, "t" * 24, ui_dist=ws.root / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {'t' * 24}"}) as client:
        for page in ("/api/today/queue", "/api/brief"):
            today = client.get(page)
            assert today.status_code == 200, today.text
            assert not any(i in today.text for i in (request, done["changeset"], CELLO, CELLO_AGAIN)), page
    assert not undo(store, done["changeset"]).skipped
    assert everything(store) == before


def test_an_answer_that_names_a_fact_outside_its_group_changes_nothing_and_asks_nothing_of_the_person(env):
    _, cfg, store = env
    first, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    far = on_file(store, CELLO, BUSINESS_ID, key="c")
    asked = answering({"summary": "x", "ops": [join(store, first, again, far)]})
    before = everything(store)
    (request,) = facts_tidy.queue(store, cfg, NOW)
    run(env, request)
    assert asked and everything(store) == before
    found = store.read().get("request", request).data
    assert found["state"] == "done" and facts_tidy.closed_quietly(found)


def test_an_answer_that_is_no_answer_leaves_the_facts_and_asks_nothing_of_the_person(env):
    _, cfg, store = env
    on_file(store, CELLO)
    on_file(store, CELLO_AGAIN, key="b")
    answering("I can't do that.")
    (request,) = facts_tidy.queue(store, cfg, NOW)
    for _ in range(12):  # each try is put back in line until the tries it gets are used
        if store.read().get("request", request).data["state"] not in ("queued", "running"):
            break
        run(env, request)
    assert facts_tidy.closed_quietly(store.read().get("request", request).data)


def test_facts_that_changed_before_its_turn_close_the_look_with_no_call(env):
    _, cfg, store = env
    _, again = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    asked = answering({"summary": "x", "ops": []})
    (request,) = facts_tidy.queue(store, cfg, NOW)
    with store.transaction() as tx:
        tx.delete("fact", again, _PM, read_version=tx.get("fact", again).version)
    run(env, request)
    assert not asked and facts_tidy.closed_quietly(store.read().get("request", request).data)


def test_a_restart_halfway_finishes_what_is_left_once_and_looks_no_further(env):
    """One project's look is done and the other's was being worked on when the app stopped."""
    ws, cfg, store = env
    pairs = {}
    for project in (PERSONAL_ID, BUSINESS_ID):
        pairs[project] = (on_file(store, CELLO, project), on_file(store, CELLO_AGAIN, project, key="b"))
    done, stopped = facts_tidy.queue(store, cfg, NOW)
    of = {r.id: r.data["about"]["id"] for r in looks(store)}
    asked = answering({"summary": "x", "ops": [join(store, *pairs[of[done]])]})
    run(env, done)
    with store.transaction() as tx:
        tx.update("request", stopped, {"state": "running"}, _PM, read_version=tx.get("request", stopped).version)

    again = Store(ws.db_path, cfg=cfg)  # the app starts anew on the same workspace
    try:
        assert requeue_interrupted(again)[0] == [stopped]
        assert facts_tidy.queue(again, cfg, NOW) == [] and len(looks(again)) == 2
        asked = answering({"summary": "x", "ops": [join(again, *pairs[of[stopped]])]})
        run((ws, cfg, again), stopped)
        assert len(asked) == 1
        assert {r.data["state"] for r in looks(again)} == {"done"}
        assert all(again.read().get("fact", repeat) is None for _, repeat in pairs.values())
        assert facts_tidy.queue(again, cfg, NOW) == [] and len(looks(again)) == 2
    finally:
        again.close()


def _put_away(store, cfg, fact: str) -> None:
    dated_facts.put_fact_away(store, cfg, [fact], "done", NOW)


def _corrected(store, cfg, fact: str) -> None:
    data = {"kind": "change_requested", "refs": [fact], "note": "It is the cello.", "at": NOW.isoformat()}
    with store.transaction() as tx:
        tx.create("signal", data, _PM)


@pytest.mark.parametrize("names_it", [_put_away, _corrected])
def test_a_repeat_the_person_put_away_or_corrected_is_joined_with_no_question(env, names_it):
    """S-3278: what the person made that names the repeat names the fact that stays; no words of theirs change."""
    _, cfg, store = env
    stays, goes = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    names_it(store, cfg, goes)
    (look,) = facts_tidy.queue(store, cfg, NOW)
    answering({"summary": "x", "ops": [join(store, stays, goes)]})
    cs = run(env, look)
    assert [o["status"] for o in store.read().get("changeset", cs).data["ops"]] == ["applied"]
    assert store.read().get("fact", goes) is None
    assert any(stays in s.data["refs"] for s in store.read().list("signal"))


def test_a_join_that_waits_can_be_let_in(env, monkeypatch):
    """The step a yes lets in is itself a record that names the repeat; it is never rewritten under its own yes."""
    from engine import applier

    _, cfg, store = env
    stays, goes = on_file(store, CELLO), on_file(store, CELLO_AGAIN, key="b")
    (look,) = facts_tidy.queue(store, cfg, NOW)
    answering({"summary": "x", "ops": [join(store, stays, goes)]})
    waits = [applier.Problem("made-confirm", "hold", 0, applier.MADE_WAITS)]
    monkeypatch.setattr(applier, "_made_record_holds", lambda *a, **k: waits)
    cs = run(env, look)
    assert [o["status"] for o in store.read().get("changeset", cs).data["ops"]] == ["held"]
    applier.release(store, cfg, cs, 0)
    assert store.read().get("fact", goes) is None and store.read().get("fact", stays) is not None


def test_the_worker_makes_the_look_once_after_everything_else(env):
    from engine.worker import Events, Worker, run_rank

    ws, cfg, store = env
    on_file(store, CELLO)
    on_file(store, CELLO_AGAIN, key="b")
    (made,) = Worker(ws, store, cfg, Events(), now=lambda: NOW).tidy_facts_if_due()
    assert Worker(ws, store, cfg, Events(), now=lambda: NOW).tidy_facts_if_due() == []
    data = store.read().get("request", made).data
    assert run_rank(data) > run_rank({"task": "notes", "origin": "input"})


def test_a_reached_spending_limit_holds_the_look_with_no_call_and_says_why(env):
    ws, cfg, store = env
    path = ws.config_dir / "ai.yaml"
    text = path.read_text(encoding="utf-8")
    none_left = ("notes: {per_day_usd: 1.5}", "notes: {per_day_usd: 1.5}\n    tidy-facts: {per_day_usd: 0}")
    for was, now in [*CHARGES, none_left]:
        assert was in text
        text = text.replace(was, now)
    path.write_text(text, encoding="utf-8")
    on_file(store, CELLO)
    on_file(store, CELLO_AGAIN, key="b")
    asked = answering({"summary": "x", "ops": []})
    (request,) = facts_tidy.queue(store, cfg, NOW)
    run(env, request)
    held = store.read().get("request", request).data
    assert not asked and held["state"] not in ("done", "running") and held["waiting"] and held["cause"]
    assert facts_tidy.queue(store, cfg, NOW) == [], "waiting for the limit is no reason to look again"


def test_the_look_over_many_facts_lets_a_screen_go_first_all_along(env):
    """One long step of plain computing holds up every screen that asks for something, so it stops for them often."""
    _, cfg, store = env
    for n in range(2 * facts_tidy._AT_A_TIME):
        on_file(store, f"The {chr(97 + n % 26)}{chr(97 + n // 26)} music stand is in the hall.", key=f"k{n}")
    went = []
    facts_tidy.groups(store, cfg, give_way=lambda: went.append(1))
    assert len(went) >= 4  # twice while they are read, and twice while they are held against each other
