"""The days of a project itself (design 6.7, 7.18): when it started and when it was published or done stand on it, on
its page and the Timeline, with the words they came from; they never remind, and a met target day isn't late."""

from __future__ import annotations

from datetime import date

from engine import dated_facts, project_health, project_knows, timeline
from tests.test_dated_facts import NOW, apply, env  # noqa: F401

OUT = "The guide was published on October 1, 2026."


def _project(env) -> str:  # noqa: F811
    _, _, store = env
    return next(p.id for p in store.read().list("project") if not p.data.get("area"))


def _out(project: str | None, **more) -> dict:
    op = {"op": "fact", "text": OUT, "evidence": {"quote": OUT}, "on": "2026-10-01", "on_kind": "finished", **more}
    return {**op, "project": project} if project else op


def test_a_day_the_project_was_finished_shows_on_it_and_on_the_timeline_and_never_reminds(env):  # noqa: F811
    _, cfg, store = env
    project = _project(env)
    _, (op, *rest) = apply(env, [_out(project)], raw=OUT)
    fact = op["records"][0]["id"]
    assert not rest  # no reminder is proposed for it
    (row,) = [f for f in project_knows.knows(store.read(), project, cfg)["facts"] if f["id"] == fact]
    assert (row["on"], row["on_kind"]) == ("2026-10-01", "finished")
    shown = timeline._items(store, cfg, NOW, date(2026, 9, 28), date(2026, 10, 4))
    assert [(where, i.detail) for where, i in shown if i.id == fact] == [(project, "finished")]


def test_the_day_of_a_project_names_the_project(env):  # noqa: F811
    _, (op,) = apply(env, [_out(None)], raw=OUT)
    assert not op["records"] and "name it in project" in op["reason"]


def test_a_target_day_that_was_met_is_not_called_passed(env):  # noqa: F811
    _, _, store = env
    project = _project(env)
    asked = {"meaning": "open", "overdue": 0, "last_change": NOW.isoformat(), "target": "2026-10-05"}
    asked |= {"today": date(2026, 10, 20), "quiet_after_weeks": 4}
    assert project_health.read(**asked).disagrees
    assert dated_facts.finished_projects(store.read(), date(2026, 10, 20)) == set()
    apply(env, [_out(project)], raw=OUT)
    done = dated_facts.finished_projects(store.read(), date(2026, 10, 20))
    assert done == {project}
    met = project_health.read(**asked, finished=project in done)
    assert not met.target_passed and not met.disagrees
    assert dated_facts.finished_projects(store.read(), date(2026, 9, 30)) == set()
