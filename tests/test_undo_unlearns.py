"""Undo that undoes (design 6.22, 7.20): Undo of an act the person took on a screen puts every record back to the values
it had, and takes back the correction the act recorded, that exact one, so nothing is learned from a mis-click. One test
walks every such Undo as the screen calls it, and another names every place in the code that records a correction, so a
new one is looked at before it ships. People, senders and words are made up or come from the fixtures."""

# ruff: noqa: F811

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from engine import handled, learn, reversal, set_aside
from engine.quality import counts
from tests.test_done_tab import ME, OTHER, QUOTE, close, make
from tests.test_done_tab import api as done_api  # noqa: F401
from tests.test_handled import app, get, handled_snapshot, row, start_acted  # noqa: F401
from tests.test_handled_closed import client_for
from tests.test_handled_work import make_result, make_source
from tests.test_silent_closes import closed_by_a_rule
from tests.test_version_choices import questions, read, saved_of
from tests.test_version_choices import start as start_folder
from tests.test_versions import folder, save  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
#: The records an act changes and its Undo puts back.
KINDS = ("action", "question", "snapshot", "request", "project", "changeset", "fact")


@dataclass
class Act:
    """One act on a screen: the store it runs on, what does it and what its toast's Undo calls."""

    store: Any
    do: Callable[[], Any]
    undo: Callable[[Any], Any]


def _held(store) -> dict[tuple[str, str], dict[str, Any]]:
    view = store.read()
    return {(r.kind, r.id): r.data for kind in KINDS for r in view.list(kind)}


def _live(store) -> list[Any]:
    return [s for s in store.read().list("signal") if counts(s)]


def _to_learn(store) -> list[str]:
    """The learning runs still waiting to read a correction."""
    waiting = [r for r in store.read().list("request") if learn.is_learning(r.data["task"])]
    return [r.id for r in waiting if r.data["state"] == "queued" and not r.data.get("dismissed")]


def _post(client, path, **body):
    done = client.post(path, json=body)
    assert done.status_code == 200, f"{path}: {done.text}"
    return done.json()


# ---- the acts ------------------------------------------------------------------------------------------------------


@pytest.fixture
def acts(request) -> Act:
    return ACTS[request.param](request)


def _bring_in(way: str):
    def made(request) -> Act:
        _, _, store, client, base = request.getfixturevalue("app")
        item = row(get(client, base, tab="set_aside"), "Sale sale-a")

        def undo(done):
            _post(client, f"{base}/mail/{item['id']}/set-aside", section=done["section"], restore=done["was"])

        def do():
            version = store.read().get("snapshot", item["id"]).version
            return _post(client, f"{base}/handled/{item['id']}/{way}", read_version=version)

        return Act(store, do, undo)

    return made


def _read_as_work(request) -> Act:
    _, _, store, client, base = request.getfixturevalue("app")
    item = row(get(client, base, tab="read"), "Lunch is moved")

    def undo(_done):
        version = store.read().get("snapshot", item["id"]).version
        _post(client, f"{base}/handled/{item['id']}/undo", read_version=version)

    return Act(store, lambda: _post(client, f"{base}/handled/{item['id']}/work", read_version=item["version"]), undo)


def _reopen(request) -> Act:
    client, store, _ = request.getfixturevalue("done_api")
    action = make(store, "Send the proof sheet", notes="Two copies.")
    close(store, action, by="assistant", quote=QUOTE, credit=[OTHER])
    return Act(
        store,
        lambda: _post(client, f"/api/actions/{action}/status", status="open"),
        lambda _: _post(client, f"/api/actions/{action}/reopen/undo"),
    )


def _reconsider(request) -> Act:
    ws, _, store, client, base = request.getfixturevalue("app")
    asked, _ = make_result(store, make_source(ws, store))
    return Act(
        store,
        lambda: _post(client, f"{base}/handled/work/{asked}/reconsider"),
        lambda done: _post(client, f"{base}/handled/work/{done['request']}/reconsider/undo"),
    )


def _closer_look(request) -> Act:
    ws, cfg, store, closed = closed_by_a_rule(request.getfixturevalue("tmp_path"))
    client, base = client_for(ws, cfg)
    version = store.read().get("request", closed).version
    return Act(
        store,
        lambda: _post(client, f"{base}/requests/{closed}/closer-look", read_version=version),
        lambda _: _post(client, f"{base}/requests/{closed}/closer-look/undo"),
    )


def _not_same_document(request) -> Act:
    root, ws, cfg, store = start_folder(request.getfixturevalue("folder"), "Agenda v1.md", "Agenda v2.md")
    save(root, "Agenda v1.md", "edited", 10)
    closed = store.read().get("request", read(root, ws, cfg, store, 1).changed[0])
    client, base = client_for(ws, cfg)
    saved = saved_of(store, "Agenda v1.md").id
    return Act(
        store,
        lambda: _post(client, f"{base}/versions/{saved}/apart", request=closed.id, read_version=closed.version),
        lambda done: _post(client, f"{base}/versions/undo", **{k: v for k, v in done.items() if k in _UNDO_FIELDS}),
    )


def _same_document(request) -> Act:
    root, ws, cfg, store = start_folder(request.getfixturevalue("folder"), "Budget plan v1.md", "Cost sheet v2.md")
    client, base = client_for(ws, cfg)
    saved = saved_of(store, "Budget plan v1.md").id
    return Act(
        store,
        lambda: _post(client, f"{base}/versions/{saved}/same", other="Cost sheet v2.md"),
        lambda done: _post(client, f"{base}/versions/undo", **{k: v for k, v in done.items() if k in _UNDO_FIELDS}),
    )


def _current_copy(request) -> Act:
    root, ws, cfg, store = start_folder(request.getfixturevalue("folder"), "Plan.md", "Plan DRAFT.md")
    save(root, "Plan.md", "edited", 10)
    read(root, ws, cfg, store, 1)
    (asked,) = questions(store)
    client, base = client_for(ws, cfg)
    return Act(
        store,
        lambda: _post(client, f"{base}/versions/answer/{asked.id}", file="Plan.md"),
        lambda done: _post(client, f"{base}/versions/undo", **{k: v for k, v in done.items() if k in _UNDO_FIELDS}),
    )


_UNDO_FIELDS = ("changes", "request", "asked", "signal")
ACTS: dict[str, Callable[[Any], Act]] = {
    "Bring it in, as work": _bring_in("work"),
    "Bring it in, as personal": _bring_in("personal"),
    "Treat as work, on mail read with nothing to do": _read_as_work,
    "Reopen a to-do the assistant closed": _reopen,
    "Ask to reconsider": _reconsider,
    "Take a closer look at what a rule closed": _closer_look,
    "Not the same document": _not_same_document,
    "Same document as": _same_document,
    "The answer to which copy is the current one": _current_copy,
}


@pytest.mark.parametrize("acts", ACTS, indirect=True)
def test_undo_puts_every_record_back_and_teaches_nothing(acts):
    before, signals, learning = _held(acts.store), {s.id for s in _live(acts.store)}, set(_to_learn(acts.store))
    done = acts.do()
    assert {s.id for s in _live(acts.store)} - signals, "the act is a correction the assistant learns from"
    assert set(_to_learn(acts.store)) - learning
    acts.undo(done)
    assert {s.id for s in _live(acts.store)} == signals, "the correction was taken back with the act"
    assert set(_to_learn(acts.store)) == learning, "and nothing is left to learn from it"
    after = _held(acts.store)
    assert {key: after.get(key) for key in before} == before, "every record has the values it had"
    left = [after[key] for key in after.keys() - before.keys() if key[0] == "request"]
    assert all(r.get("dismissed") or r["state"] == "done" for r in left), "and nothing it asked for will run"


@pytest.mark.parametrize("acts", ["Bring it in, as work", "Reopen a to-do the assistant closed"], indirect=True)
def test_only_the_correction_of_the_act_that_was_undone_is_taken_back(acts):
    first = acts.do()
    acts.undo(first)
    second = acts.do()
    (kept,) = _live(acts.store)
    assert kept.data["note"] != reversal.TAKEN_BACK
    assert len(_to_learn(acts.store)) == 1
    acts.undo(second)
    assert not _live(acts.store)


# ---- every place that records a correction -------------------------------------------------------------------------

#: Its Undo is walked above.
WALKED = "walked"
#: The act is a change with the change's own Undo, which puts the records back. The person's own drop, rewording, answer
#: or edit of the assistant's work stays a correction when the change is undone: a recorded decision (design 6.22).
CHANGE = "a change's own Undo; the design keeps this correction"
#: No screen offers an Undo for it.
NONE = "no Undo is offered"
#: The kind of signal teaches nothing: it is counted, or it keeps a line away, and its own Undo marks it.
COUNTED = "teaches nothing"

PLACES = {
    ("api/ask_routes.py", "correct_answer"): NONE,
    ("api/knowledge_routes.py", "act"): COUNTED,
    ("api/knowledge_routes.py", "rule_review_not_now"): COUNTED,
    ("api/setup_routes.py", "sorting_rule"): COUNTED,
    ("api/watch_routes.py", "versions_answer"): WALKED,
    ("engine/answer_about_mail.py", "answer"): "walked in tests/test_answer_about_mail.py",
    ("engine/answer_feedback.py", "give"): COUNTED,
    ("engine/applier.py", "_correct_question"): CHANGE,
    ("engine/applier.py", "_review_reply"): CHANGE,
    ("engine/applier.py", "_record_draft_correction"): CHANGE,
    ("engine/applier.py", "_record_dropped"): CHANGE,
    ("engine/applier.py", "_record_owner_correction"): CHANGE,
    ("engine/applier.py", "_record_routed"): CHANGE,
    ("engine/applier.py", "decline_held_many"): "walked in tests/test_held_ask.py",
    ("engine/applier.py", "fold_unowned"): CHANGE,
    ("engine/areas.py", "dismiss"): COUNTED,
    ("engine/closes.py", "take_closer_look"): WALKED,
    ("engine/corrections.py", "answered_assistant"): CHANGE,
    ("engine/corrections.py", "missed_one"): NONE,
    ("engine/corrections.py", "request_change"): NONE,
    ("engine/dated_facts.py", "put_fact_away"): "walked in tests/test_line_ways.py",
    ("engine/dispatcher.py", "send_back"): NONE,
    ("engine/dispatcher.py", "undo_changeset_in"): "it is an Undo itself",
    ("engine/draft_offer.py", "decline"): COUNTED,
    ("engine/endings.py", "answer"): CHANGE,
    ("engine/entry_guests.py", "decline"): COUNTED,
    ("engine/entry_same.py", "decline"): COUNTED,
    ("engine/entry_ties.py", "decline"): COUNTED,
    ("engine/filing.py", "keep"): COUNTED,
    ("engine/filing.py", "move"): COUNTED,
    ("engine/filing.py", "wrong_side"): CHANGE,
    ("engine/followups.py", "mark_followed_up"): "its Undo takes it back by its time (`unmark_followed_up`)",
    ("engine/followups.py", "mark_sent"): "walked in tests/test_learn_correction.py",
    ("engine/followups.py", "put_on_hold"): COUNTED,
    ("engine/followups.py", "take_off_hold"): COUNTED,
    ("engine/handled.py", "_read_again"): WALKED,
    ("engine/handled_work.py", "reconsider"): WALKED,
    ("engine/next_steps.py", "_set_aside"): CHANGE,
    ("engine/open_items.py", "reopen_in"): WALKED,
    ("engine/pairs.py", "correct"): "the learning tests' own stand-in for the screens",
    ("engine/pairs.py", "decide"): "the learning tests' own stand-in for the screens",
    ("engine/patterns.py", "choose"): COUNTED,
    ("engine/person_look.py", "_rejected"): COUNTED,
    ("engine/person_look.py", "keep"): COUNTED,
    ("engine/person_look.py", "take_back"): COUNTED,
    ("engine/review_batches.py", "dismiss"): COUNTED,
    ("engine/sent_version.py", "_record_match"): NONE,
    ("engine/set_aside.py", "bring_in"): WALKED,
    ("engine/set_aside.py", "set_aside_by_person"): COUNTED,
    ("engine/outcome.py", "record_review_time"): COUNTED,
    ("engine/shared_mailbox.py", "_wrote"): COUNTED,
    ("engine/suggestions.py", "put_off"): COUNTED,
    ("engine/suggestions.py", "snooze"): COUNTED,
    ("engine/typed_rule.py", "save"): NONE,
    ("engine/version_choices.py", "link"): WALKED,
    ("engine/version_choices.py", "split"): WALKED,
    ("engine/week_ahead.py", "set_aside"): COUNTED,
    ("engine/promises.py", "not_about"): CHANGE,
    ("engine/whose.py", "answer"): COUNTED,
    ("engine/whose.py", "ask_again"): CHANGE,
}
#: The helpers the places above call.
HELPERS = {
    ("engine/dispatcher.py", "signal"),
    ("engine/dispatcher.py", "signal_in"),
    ("engine/learn.py", "record"),
    ("engine/learn.py", "record_edits"),
    ("engine/version_choices.py", "_signal"),
}


def _names_a_recorder(call: ast.Call, taken: set[str]) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id in taken
    named = f"{f.value.id}.{f.attr}" if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
    return named in ("learn.record", "dispatcher.signal", "dispatcher.signal_in")


def _recorders() -> set[tuple[str, str]]:
    """Every function of the engine and the API that records a signal, by file and name."""
    found: set[tuple[str, str]] = set()
    own = {"dispatcher.py": {"signal", "signal_in"}, "learn.py": {"record"}, "version_choices.py": {"_signal"}}
    for path in sorted([*(ROOT / "engine").rglob("*.py"), *(ROOT / "api").rglob("*.py")]):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        names = [a for n in imports if n.module in ("engine.dispatcher", "engine.learn") for a in n.names]
        taken = {a.asname or a.name for a in names if a.name in ("signal", "signal_in", "record")}
        taken |= own.get(path.name, set())
        for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            inner = [f for f in ast.walk(function) if isinstance(f, ast.FunctionDef) and f is not function]
            nested = {id(c) for f in inner for c in ast.walk(f)}
            calls = [n for n in ast.walk(function) if isinstance(n, ast.Call) and id(n) not in nested]
            if any(_names_a_recorder(call, taken) for call in calls):
                found.add((path.relative_to(ROOT).as_posix(), function.name))
    return found


def test_every_place_that_records_a_correction_says_how_its_undo_unlearns():
    assert _recorders() - HELPERS == set(PLACES)


def test_what_is_said_to_teach_nothing_queues_no_learning():
    """The kinds the places marked as counted record are none of the kinds a learning run reads."""
    never = {"suggestion_dismissed", "suggestion_chosen", "dismissed", "not_now", "kept", "retired", "discarded"}
    assert not (never | {"set_aside", "put_on_hold", "taken_off_hold", "answer_helpful"}) & set(learn.TEACHES)


# ---- the message can be read again before anything is touched ------------------------------------------------------


def _everything(store) -> tuple[dict, int]:
    return _held(store), len(store.read().ledger())


def _treat(client, base, store, snap):
    from engine import sides

    personal = sides.personal_project(store.read(), store.plugins.cfg)
    return client.post(f"{base}/handled/{snap.id}/treat-as", json={"read_version": snap.version, "side": personal})


def test_treat_as_on_mail_whose_mailbox_was_removed_reads_the_copy_kept_here(tmp_path):
    ws, cfg, store, client, base = start_acted(tmp_path)
    try:
        snap = handled_snapshot(store)
        assert [f for f in store.read().list("fact") if not f.data.get("retired")]
        read_as = client.get(f"{base}/settings").json()["fingerprint"]
        _post(client, f"{base}/watch/sources/m/remove", fingerprint=read_as)
        treated = _treat(client, base, store, snap)
        assert treated.status_code == 200, treated.text
        again = store.read().get("request", treated.json()["request"])
        assert again.data["state"] == "queued" and again.data["project"]
        standing = [f for f in store.read().list("fact") if not f.data.get("retired")]
        assert standing == [], "what the first reading made is taken back"
    finally:
        store.close()


def test_treat_as_on_mail_whose_text_is_gone_is_refused_and_takes_nothing_away(tmp_path):
    ws, cfg, store, client, base = start_acted(tmp_path)
    try:
        snap = handled_snapshot(store)
        for kept in [*ws.sources_dir.rglob("*"), *ws.root.rglob(f"*{snap.data['content_hash']}*")]:
            if kept.is_file():
                kept.unlink()
        before = _everything(store)
        assert _treat(client, base, store, snap).status_code == 409
        assert _everything(store) == before
    finally:
        store.close()


@pytest.mark.parametrize("tab", ["set_aside", "read", "handled"])
def test_a_treat_as_that_fails_part_way_leaves_everything_as_it_was(tab, app, tmp_path, monkeypatch):
    """The correction is the last thing written; when it can't be, nothing before it stays."""
    closing = None
    if tab == "handled":
        ws, cfg, store, _, _ = start_acted(tmp_path / "acted")
        closing = store
        item = handled_snapshot(store).id
        act = lambda: handled.treat_handled(ws, store, cfg, item, project=None)  # noqa: E731
    else:
        ws, cfg, store, client, base = app
        title = "Sale sale-a" if tab == "set_aside" else "Lunch is moved"
        item = row(get(client, base, tab=tab), title)["id"]
        act = (
            (lambda: set_aside.bring_in(ws, store, cfg, item, personal=False))
            if tab == "set_aside"
            else (lambda: handled.treat_read(ws, store, cfg, item, project=None))
        )
    before = _everything(store)

    def broken(*args, **kwargs):
        raise RuntimeError("the correction could not be written")

    monkeypatch.setattr(learn, "record", broken)
    with pytest.raises(RuntimeError):
        act()
    assert _everything(store) == before
    if closing is not None:
        closing.close()


# ---- what an Undo refuses ------------------------------------------------------------------------------------------


def test_undo_of_bring_it_in_is_refused_once_the_assistant_has_started_and_changes_nothing(app):
    from engine.storage import WriteContext

    _, _, store, client, base = app
    item = row(get(client, base, tab="set_aside"), "Sale sale-a")
    done = _post(client, f"{base}/handled/{item['id']}/work", read_version=item["version"])
    with store.transaction() as tx:
        request = tx.get("request", done["request"])
        w = WriteContext(actor="engine", trust="trusted", op="test.started")
        tx.update("request", request.id, {"state": "running"}, w, read_version=request.version)
    before = _everything(store)
    body = {"section": done["section"], "restore": done["was"]}
    assert client.post(f"{base}/mail/{item['id']}/set-aside", json=body).status_code == 409
    assert _everything(store) == before


def test_undo_of_reopen_puts_the_done_tab_back_with_who_closed_it_and_the_words(done_api):
    client, store, _ = done_api
    action = make(store, "Send the proof sheet")
    close(store, action, by="assistant", quote=QUOTE, credit=[OTHER])
    row_of = lambda: next(r for r in client.get("/api/open-items/done").json()["actions"] if r["id"] == action)  # noqa: E731
    before = row_of()
    assert before["closed_by"] == "assistant" and before["reason"] == QUOTE
    _post(client, f"/api/actions/{action}/status", status="open")
    _post(client, f"/api/actions/{action}/reopen/undo")
    assert {**row_of(), "version": 0} == {**before, "version": 0}
    # Reopened again, it is a correction again: the close is still the assistant's.
    _post(client, f"/api/actions/{action}/status", status="open")
    (again,) = _live(store)
    assert again.data["changeset"] == "CS-900"


def test_undo_of_a_second_reopening_leaves_the_first_correction_and_credits_the_person_who_closed_it(done_api):
    """The assistant closed it wrongly, the person reopened it and did it themselves, and then reopened it by a slip."""
    client, store, _ = done_api
    action = make(store, "Send the proof sheet")
    close(store, action, by="assistant", quote=QUOTE, credit=[OTHER])
    _post(client, f"/api/actions/{action}/status", status="open")
    (first,) = _live(store)
    taught = {r.id for r in store.read().list("request") if r.data["state"] == "queued"}
    _post(client, f"/api/actions/{action}/status", status="done")
    row_of = lambda: next(r for r in client.get("/api/open-items/done").json()["actions"] if r["id"] == action)  # noqa: E731
    before = row_of()
    assert before["closed_by"] == "you"
    _post(client, f"/api/actions/{action}/status", status="open")
    _post(client, f"/api/actions/{action}/reopen/undo")
    assert [s.id for s in _live(store)] == [first.id], "the first correction was true, so it stands"
    assert {r.id for r in store.read().list("request") if r.data["state"] == "queued"} == taught
    after = row_of()
    assert (after["closed_by"], after["reason"], after["done_by"]) == ("you", None, before["done_by"])


def test_undo_of_reopening_ones_own_close_restores_the_credit_and_there_is_no_undo_without_a_reopening(done_api):
    client, store, _ = done_api
    action = make(store, "Pay the deposit")
    close(store, action, credit=[OTHER])
    assert client.post(f"/api/actions/{action}/reopen/undo").status_code == 409
    _post(client, f"/api/actions/{action}/status", status="open")
    assert not _live(store), "the person's own close isn't a correction"
    _post(client, f"/api/actions/{action}/reopen/undo")
    held = store.read().get("action", action).data
    assert (held["status"], held["done_by"], held["reported_by"]) == ("done", [OTHER], ME)


def test_undo_of_reopen_is_refused_when_the_to_do_changed_since(done_api):
    from tests.test_done_tab import _PM

    client, store, _ = done_api
    action = make(store, "Send the proof sheet")
    close(store, action, by="assistant", quote=QUOTE)
    _post(client, f"/api/actions/{action}/status", status="open")
    with store.transaction() as tx:
        cur = tx.get("action", action)
        tx.update(
            "action", action, {"status": "dropped", "dropped_reason": "Not needed"}, _PM, read_version=cur.version
        )
    assert client.post(f"/api/actions/{action}/reopen/undo").status_code == 409
    assert store.read().get("action", action).data["status"] == "dropped"
