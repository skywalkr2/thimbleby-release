"""The filters that decide which items a likeness check may compare with (`own_items`, `kept_to`) work out each
project's and each source's side once per filter, so a save's cost does not grow with the number of items, and their
answers are those of the unmemoized lookup."""

from __future__ import annotations

from engine import provenance
from tests import trust_fixture as shared
from tests.trust_fixture import make

base, env, four = shared.base, shared.env, shared.four

MANY = 40


class CountingView:
    """A read view that counts single-record reads."""

    def __init__(self, view):
        self._view = view
        self.gets = 0

    def get(self, kind, record_id, *a, **k):
        self.gets += 1
        return self._view.get(kind, record_id, *a, **k)

    def __getattr__(self, name):
        return getattr(self._view, name)


def _fill(four, per_side: int) -> list:
    me = four.me
    for side in ("personal", "biza", "job", "bizb"):
        for i in range(per_side):
            make(four.store, "action", text=f"{side} item {i}", owners=[{"person": me}], project=four.ids[side])
    for i in range(per_side):  # on no side, and from a source on a side
        make(four.store, "action", text=f"loose item {i}", owners=[{"person": me}])
        make(
            four.store,
            "action",
            text=f"sourced item {i}",
            owners=[{"person": me}],
            source=four.held["job"].source,
        )
    return four.store.read().list("action")


def test_the_filters_read_each_project_and_source_once_however_many_items_there_are(four):
    records = _fill(four, MANY)
    counting = CountingView(four.store.read())
    mine = frozenset({four.ids["job"]})
    keep = provenance.own_items(counting, four.cfg, mine)
    for record in records:
        keep(record)
    after_own = counting.gets
    for record in records:
        keep(record)
    assert counting.gets == after_own, "a second pass over the same items reads nothing more"
    # four sides plus a source, each read at most a few times, never once per item
    assert after_own < 20, f"{after_own} reads for {len(records)} items"
    counting.gets = 0
    kept = provenance.kept_to(counting, four.cfg, mine, "action")
    for record in records:
        kept(record)
    assert counting.gets < 20, f"{counting.gets} reads for {len(records)} items"


def test_the_filters_answer_as_the_unmemoized_lookup_does(four):
    records = _fill(four, 2)
    view = four.store.read()
    cfg = four.cfg
    for mine in (
        None,
        frozenset({four.ids["job"]}),
        frozenset({four.ids["job"], four.ids["biza"]}),
        frozenset({four.ids["personal"]}),
    ):
        keep = provenance.own_items(view, cfg, mine)
        kept = provenance.kept_to(view, cfg, mine, "action")
        for record in records:
            theirs = provenance.sides_of_data(view, cfg, record.data)
            expected_own = bool(theirs and mine and theirs & mine) if mine else not theirs
            assert keep(record) == expected_own
            assert kept(record) == (not provenance.elsewhere(mine, theirs)) if mine else kept(record)


def _save_counts(four, monkeypatch, per_side: int) -> tuple[int, int, str]:
    """Save one new to-do through the normal entry point (`add_todo.add`, the save route's call) and count how often the
    side lookup is built and how many single records are read while it runs."""
    from engine import add_todo
    from engine.storage import Store

    _fill(four, per_side)
    builds = {"n": 0}
    real_build = provenance._project_side_lookup

    def counted_build(view, cfg):
        builds["n"] += 1
        return real_build(view, cfg)

    monkeypatch.setattr(provenance, "_project_side_lookup", counted_build)
    counters: list[CountingView] = []
    real_read = Store.read

    def counted_read(self, *a, **k):
        view = CountingView(real_read(self, *a, **k))
        counters.append(view)
        return view

    monkeypatch.setattr(Store, "read", counted_read)
    action, _changes = add_todo.add(
        four.store,
        four.cfg,
        text="a brand new thing to do",
        owners=[four.me],
        project=four.ids["job"],
    )
    monkeypatch.undo()
    assert four.store.read().get("action", action) is not None, "the new to-do was made"
    return builds["n"], sum(c.gets for c in counters), action


def test_a_save_on_a_workspace_with_several_sides_builds_the_side_filter_once_not_per_candidate(four, monkeypatch):
    builds, gets, _ = _save_counts(four, monkeypatch, MANY)
    candidates = len(four.store.read().list("action")) - 1
    assert candidates > 150
    assert builds == 1, f"the side lookup was built {builds} times for {candidates} candidates"
    # 92 on this fixture whatever the number of items (measured at 8, 40 and 160); a read per candidate adds 250
    assert gets <= 100, f"{gets} single-record reads for {candidates} candidates"
