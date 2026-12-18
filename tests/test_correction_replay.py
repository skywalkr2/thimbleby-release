"""The three-question replay (S-0929): correcting one question of three keeps the other two, with their ids,
and a distinct replacement makes three; a correction that finds its question already covered by a surviving one adds
nothing and says so; a near match alone never merges. The stub AI stands in for the assistant; nothing sleeps."""

# ruff: noqa: F811  (the fixture is imported and used by name, as the other pipeline tests do)
from engine.ai.router import Router
from engine.dispatcher import process, send_back
from engine.today_queue import queue
from tests.test_pipeline import NOW, answers, env, outcomes, run  # noqa: F401  (the fixture and helpers)

PAPER = "Which paper stock for the cover?"
FILES = "When does the printer need final files?"
JACKET = "Who signs off the jacket copy?"
THREE = {
    "ops": [{"op": "question.add", "to": "me", "title": title} for title in (PAPER, FILES, JACKET)],
}


def three_questions(env):
    """Three questions the assistant asked in one change: their ids and the change."""
    _, _, store = env
    answers(THREE)
    handed, cs = run(env, "Three open points: paper, files, jacket.")
    ids = [o["records"][0]["id"] for o in outcomes(store, cs)]
    assert [store.read().get("question", q).data["title"] for q in ids] == [PAPER, FILES, JACKET]
    return handed, cs, ids


def correct_second(env, cs, redo_answer):
    """Not right on the second question, and the redo's answer once it has run."""
    ws, cfg, store = env
    redo = send_back(store, cs, "Not that one", NOW, ops=[1])
    answers(redo_answer)
    assert process(ws, store, cfg, Router(cfg, store, env={}), redo, now=NOW) is not None
    return redo


def open_titles(store):
    return {q.id: q.data["title"] for q in store.read().list("question") if q.data["status"] == "open"}


def question_lines(env):
    ws, cfg, store = env
    return [line.question for line in queue(ws, store, cfg, NOW) if line.kind == "question"]


def test_a_distinct_replacement_makes_two_kept_and_one_replacement_with_the_kept_ids_unchanged(env):
    _, _, store = env
    handed, cs, (first, second, third) = three_questions(env)
    redo = correct_second(
        env, cs, {"ops": [{"op": "question.add", "to": "me", "title": "By what date must the printer have the files?"}]}
    )
    # The corrected question left; the other two are the very records they were, each asked once.
    assert [o["status"] for o in outcomes(store, cs)] == ["applied", "undone", "applied"]
    now = open_titles(store)
    assert second not in now and now[first] == PAPER and now[third] == JACKET
    # The receipt: the redo's one change made one question, and the earlier attempt is retired in its favour.
    new_cs = store.read().get("request", redo).data["changeset"]
    ((status, replacement),) = [(o["status"], o["records"][0]["id"]) for o in outcomes(store, new_cs)]
    assert status == "applied" and replacement not in (first, second, third) and "printer" in now[replacement]
    assert store.read().get("request", handed.request).data["superseded_by"] == redo
    # One line for each question the person is asked, none twice, none for the one that was corrected.
    lines = question_lines(env)
    assert {first, third, replacement} <= set(lines) and second not in lines
    assert len(lines) == len(set(lines))
    # One correction was recorded, with the person's words.
    sent_back = [s.data for s in store.read().list("signal") if s.data["kind"] == "sent_back"]
    assert len(sent_back) == 1 and "Not that one" in sent_back[0]["note"] and sent_back[0]["changeset"] == cs
    assert sent_back[0]["corrected"] == [second] and not sent_back[0].get("resolved_by")


def test_a_correction_the_surviving_questions_already_cover_keeps_them_and_adds_nothing_and_says_which(env):
    _, _, store = env
    handed, cs, (first, second, third) = three_questions(env)
    said = "The question about the files was dropped: the paper question already covers it."
    before = set(open_titles(store))
    redo = correct_second(env, cs, {"ops": [{"op": "note", "text": said, "question": first}]})
    now = open_titles(store)
    assert second not in now and (now[first], now[third]) == (PAPER, JACKET)
    lines = question_lines(env)
    assert {first, third} <= set(lines) and second not in lines and len(lines) == len(set(lines))
    assert set(now) == before - {second}, "the corrected question left and none was added"
    # What the correction resolved is on record in the redo's change (its note) and in the correction's own signal.
    new_cs = store.read().get("request", redo).data["changeset"]
    (done,) = outcomes(store, new_cs)
    assert done["status"] == "applied" and done["op"]["text"] == said
    assert done["op"]["question"] == first
    # The receipt names the surviving question in words, and the signal carries both ids as data.
    assert PAPER in done["label"] and first not in done["label"]
    (sent_back,) = [s.data for s in store.read().list("signal") if s.data["kind"] == "sent_back"]
    assert sent_back["note"] == "Not that one"
    assert sent_back["corrected"] == [second] and sent_back["resolved_by"] == first


def test_a_near_match_alone_never_merges_two_questions(env):
    _, _, store = env
    handed, cs, (first, second, third) = three_questions(env)
    # Worded almost as the surviving paper question is: both stay as separate records, neither changed.
    correct_second(
        env, cs, {"ops": [{"op": "question.add", "to": "me", "title": "Which paper stock should the cover use?"}]}
    )
    now = open_titles(store)
    assert now[first] == PAPER and now[third] == JACKET
    twins = [t for q, t in now.items() if "paper stock" in t]
    assert sorted(twins) == sorted([PAPER, "Which paper stock should the cover use?"])
    assert len([line for line in question_lines(env) if line in now]) == 3
