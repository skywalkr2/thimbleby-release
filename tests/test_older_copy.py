"""A source that serves an older copy is never news (S-0685): the newest copy seen is kept, an older one is never
compared, stored or filed, and the screen says so."""

from __future__ import annotations

from datetime import timedelta

import pytest
import yaml

from engine.config import load_config
from engine.storage import Store
from engine.watch import refresh
from tests.test_watch import NOW, make

V3 = [{"key": "a", "title": "Plan", "text": "Version three\nLunch at noon."}]
V2 = [{"key": "a", "title": "Plan", "text": "Version two\nLunch at one."}]


def read_as(ws, store, items, made, at):
    store.close()
    current = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    current["sources"] = [
        {
            "id": "s",
            "connector": "fake",
            "label": "Board",
            "first_run": "all",
            "settings": {"items": items, "generated_at": made.isoformat()},
        }
    ]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(current), encoding="utf-8")
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    return store, refresh(ws, store, cfg, "s", at), cfg


def test_v3_then_v2_then_v3_files_one_change_and_says_the_older_copy_was_not_compared(tmp_path):
    ws, cfg, store = make(tmp_path, [])
    try:
        t3, t2 = NOW - timedelta(hours=1), NOW - timedelta(hours=5)
        store, first, cfg = read_as(ws, store, V3, t3, NOW)
        store, older, cfg = read_as(ws, store, V2, t2, NOW + timedelta(hours=1))
        store, again, cfg = read_as(ws, store, V3, t3, NOW + timedelta(hours=2))
        assert len(first.new) == 1
        assert (older.new, older.changed, older.removed) == ([], [], [])
        assert older.note == "The source served an older copy; nothing compared."
        assert (again.new, again.changed, again.removed) == ([], [], [])
        assert len(store.read().list("request")) == 1
        runs = store.read().find("watch_run", {"source": "s"})
        assert [bool(r.data.get("older_copy")) for r in runs] == [False, True, False]
    finally:
        store.close()


def _reader(ws, store):
    """A read of one item of a source that says no time of its own, as a folder's files are read."""
    holder = {"store": store}

    def read(items, at):
        holder["store"].close()
        current = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
        current["sources"] = [
            {"id": "s", "connector": "fake", "label": "Board", "first_run": "all", "settings": {"items": items}}
        ]
        (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(current), encoding="utf-8")
        fresh = load_config(ws.config_dir, env={})
        holder["store"] = Store(ws.db_path, cfg=fresh)
        return refresh(ws, holder["store"], fresh, "s", at)

    return read, holder


def test_an_item_with_an_earlier_time_than_its_saved_copy_is_filed_with_a_hint_that_it_may_be_older(tmp_path):
    """S-0774: a folder's file put back from a backup has an older file time; the change is filed, never dropped."""
    from engine.packet import build

    ws, cfg, store = make(tmp_path, [])
    read, holder = _reader(ws, store)
    try:
        t3, t2 = (NOW - timedelta(hours=1)).isoformat(), (NOW - timedelta(hours=5)).isoformat()
        plan = {"key": "a", "title": "Plan"}
        assert len(read([{**plan, "text": "Version three", "changed_at": t3}], NOW).new) == 1
        back = read([{**plan, "text": "Version two", "changed_at": t2}], NOW + timedelta(hours=1))
        assert len(back.changed) == 1  # filed whatever its time
        request = holder["store"].read().get("request", back.changed[0])
        assert request.data["older_item"] is True
        cfg = load_config(ws.config_dir, env={})
        packet = build(ws, holder["store"], cfg, request.id, NOW.date())
        assert "may be an older copy" in packet.task.request
        newer = (NOW + timedelta(hours=1)).isoformat()
        edited = read([{**plan, "text": "Version four", "changed_at": newer}], NOW + timedelta(hours=2))
        assert len(edited.changed) == 1
        assert not holder["store"].read().get("request", edited.changed[0]).data.get("older_item")
    finally:
        holder["store"].close()


@pytest.mark.parametrize("returned_at", [0, None], ids=["its-old-time", "no-time"])
def test_content_matching_a_version_seen_before_is_not_filed_and_what_changed_says_it_came_back(tmp_path, returned_at):
    """S-0774: a restored or re-synced older copy, with its old time or none, isn't news; it is shown, closed by a rule,
    never read again."""
    ws, cfg, store = make(tmp_path, [])
    read, holder = _reader(ws, store)
    try:
        plan = {"key": "a", "title": "Plan"}
        t = lambda h: (NOW + timedelta(hours=h)).isoformat()  # noqa: E731
        read([{**plan, "text": "Version two", "changed_at": t(0)}], NOW)
        changed = read([{**plan, "text": "Version three", "changed_at": t(1)}], NOW + timedelta(hours=1))
        assert len(changed.changed) == 1
        when = {} if returned_at is None else {"changed_at": t(returned_at)}
        back = read([{**plan, "text": "Version two", **when}], NOW + timedelta(hours=2))
        (request,) = [holder["store"].read().get("request", r).data for r in back.changed]
        assert request["auto_closed"]["rule"] == "Older version came back"
        assert request["auto_closed"]["reason"].startswith("An older version came back")
        again = read([{**plan, "text": "Version four", "changed_at": t(3)}], NOW + timedelta(hours=3))
        assert len(again.changed) == 1  # genuinely new content is filed
    finally:
        holder["store"].close()


@pytest.mark.parametrize(
    "first, second", [("Budget: 100", "Budget: 250"), ("Review on Tuesday at 10", "Review on Thursday at 2")]
)
def test_a_real_revert_saved_now_reaches_the_assistant(tmp_path, first, second):
    """S-0774, from the #65 re-check: a figure put back or a meeting moved back, saved now, carries a newer time than
    the saved copy, so it is a change the person hears about, never "an older version came back"."""
    ws, cfg, store = make(tmp_path, [])
    read, holder = _reader(ws, store)
    try:
        plan = {"key": "a", "title": "Plan"}
        t = lambda h: (NOW + timedelta(hours=h)).isoformat()  # noqa: E731
        read([{**plan, "text": first, "changed_at": t(0)}], NOW)
        assert len(read([{**plan, "text": second, "changed_at": t(1)}], NOW + timedelta(hours=1)).changed) == 1
        back = read([{**plan, "text": first, "changed_at": t(2)}], NOW + timedelta(hours=2))
        (request,) = [holder["store"].read().get("request", r).data for r in back.changed]
        assert not request.get("auto_closed"), request.get("auto_closed")
    finally:
        holder["store"].close()


def test_data_older_than_the_sources_refresh_is_never_filed_as_news_and_the_fresh_read_files_it_once(tmp_path):
    """S-0723: old data read after a good read files nothing, keeps the earlier state and says its data is old."""
    ws, cfg, store = make(tmp_path, [])
    try:
        fresh = NOW - timedelta(hours=1)
        store, first, cfg = read_as(ws, store, V3, fresh, NOW)
        stale = NOW + timedelta(days=30)
        added = [*V3, {"key": "n", "title": "New", "text": "Brand new"}]
        store, old, cfg = read_as(ws, store, added, fresh, stale)
        assert (old.new, old.changed, old.removed) == ([], [], [])
        last = store.read().find("watch_run", {"source": "s"})[-1].data
        assert last["old_data"] is True and last["outcome"] == "ok"
        from engine import watch

        # said where the person looks (Today's line and the source's status), never only in a log
        assert watch.old_data(store, cfg, cfg.watch.sources[0], stale) is not None
        store, later, cfg = read_as(ws, store, added, stale - timedelta(hours=1), stale + timedelta(hours=1))
        assert len(later.new) == 1  # what the old read missed, filed once, when the data is fresh
        assert len(first.new) == 1
    finally:
        store.close()


def test_a_calendar_meeting_moved_back_with_no_time_of_its_own_reaches_the_assistant(tmp_path):
    """The #66 re-check (M-11): calendar items carry no time, and no time had come to count as came back, so a meeting
    moved back was closed as "an older version came back". A calendar is never a copy put back."""
    ws, cfg, store = make(tmp_path, [])
    read, holder = _reader(ws, store)
    try:
        tuesday = {"start": "2026-10-20T10:00:00+00:00", "end": "2026-10-20T11:00:00+00:00"}
        thursday = {"start": "2026-10-22T14:00:00+00:00", "end": "2026-10-22T15:00:00+00:00"}
        entry = {"key": "e1", "title": "Review"}
        read([{**entry, "text": "Review on Tuesday at 10", "event": tuesday}], NOW)
        moved = read([{**entry, "text": "Review on Thursday at 2", "event": thursday}], NOW + timedelta(hours=1))
        assert len(moved.changed) == 1
        back = read([{**entry, "text": "Review on Tuesday at 10", "event": tuesday}], NOW + timedelta(hours=2))
        (request,) = [holder["store"].read().get("request", r).data for r in back.changed]
        assert not request.get("auto_closed"), request.get("auto_closed")
    finally:
        holder["store"].close()


def _open_unreadable_question(store, cfg):
    from engine.storage import WriteContext

    with store.transaction() as tx:
        tx.create(
            "question",
            {
                "to": cfg.workspace.user.person,
                "title": "The board can't be read",
                "text": "It can't be read.",
                "kind": "decision",
                "resolves": {"kind": "watch", "source": "s"},
            },
            WriteContext(actor="watcher", trust="trusted", op="watch.problem"),
        )


def _open_questions(store):
    return [
        q
        for q in store.read().list("question")
        if q.data["status"] == "open" and (q.data.get("resolves") or {}).get("kind") == "watch"
    ]


@pytest.mark.parametrize("kind", ["older", "stale"])
def test_a_read_that_files_nothing_but_found_the_source_closes_its_cant_be_read_question(tmp_path, kind):
    ws, cfg, store = make(tmp_path, [])
    try:
        t3 = NOW - timedelta(hours=1)
        store, first, cfg = read_as(ws, store, V3, t3, NOW)
        _open_unreadable_question(store, cfg)
        assert len(_open_questions(store)) == 1
        if kind == "older":
            store, result, cfg = read_as(ws, store, V2, NOW - timedelta(hours=5), NOW + timedelta(hours=1))
            assert result.note == "The source served an older copy; nothing compared."
        else:
            store, result, cfg = read_as(ws, store, V3, t3, NOW + timedelta(hours=2000))
        assert store.read().find("watch_run", {"source": "s"})[-1].data["outcome"] == "ok"
        assert _open_questions(store) == []
    finally:
        store.close()


# ---- S-0897: the older copy is shown, and the person may use it from now on ---------------------------------------


def _accept(store, cfg):
    from engine.applier import apply_as_person

    return apply_as_person(store, cfg, [{"op": "watch.accept_copy", "source": "s"}], "Used this copy from now on")


def _older_world(tmp_path, kept):
    """Copy three read, then an older copy two served (`kept` is what both copies hold of item a)."""
    ws, cfg, store = make(tmp_path, [])
    t3, t2 = NOW - timedelta(hours=1), NOW - timedelta(hours=5)
    first = [{"key": "a", "title": "Plan", "text": kept}]
    store, one, cfg = read_as(ws, store, first, t3, NOW)
    store, older, cfg = read_as(
        ws, store, [*first, {"key": "b", "title": "Extra", "text": "Only in copy two"}], t2, NOW + timedelta(hours=1)
    )
    return ws, store, cfg, (t3, t2), one, older


def test_a_source_serving_an_older_copy_has_a_line_with_the_copys_date_and_when_the_newer_one_was_seen(tmp_path):
    from engine import watch
    from engine.today_queue import queue

    ws, store, cfg, (t3, t2), _, _ = _older_world(tmp_path, V3[0]["text"])
    try:
        found = watch.older_copy(store.read(), cfg.watch.sources[0])
        assert (
            found is not None
            and found.made_at.startswith(t2.isoformat()[:16])
            and found.newer_seen_at.startswith(NOW.isoformat()[:16])
        )
        (line,) = [x for x in queue(ws, store, cfg, NOW + timedelta(hours=2)) if x.kind == "source_older_copy"]
        assert line.source == "s" and line.at == found.made_at and line.waiting_since == found.newer_seen_at
    finally:
        store.close()


def test_an_older_copy_read_is_not_counted_as_good_coverage_by_the_progress_snapshot(tmp_path):
    from engine.acquisition import snapshot

    ws, store, cfg, _, _, _ = _older_world(tmp_path, V3[0]["text"])
    try:
        (progress,) = snapshot(store, cfg, NOW + timedelta(hours=2)).sources
        assert progress.read_state == "older_copy"
    finally:
        store.close()


def test_accepting_the_copy_compares_the_next_read_and_hands_in_only_what_differs_and_nothing_twice(tmp_path):
    from engine import watch

    ws, store, cfg, (t3, t2), one, _ = _older_world(tmp_path, V3[0]["text"])
    try:
        before = len(store.read().list("request"))
        _accept(store, cfg)
        source = cfg.watch.sources[0]
        assert watch.older_copy(store.read(), source) is None  # the line goes
        run = [r for r in store.read().find("watch_run", {"source": "s"}) if r.data.get("older_copy")][-1]
        assert str(run.data["copy_baseline"]).startswith(t2.isoformat()[:16])  # the new mark
        assert str(run.data["copy_baseline_was"]).startswith(t3.isoformat()[:16])  # the old one, kept for Undo
        items = [*V3, {"key": "b", "title": "Extra", "text": "Only in copy two"}]
        store, compared, cfg = read_as(ws, store, items, t2, NOW + timedelta(hours=3))
        assert compared.note != "The source served an older copy; nothing compared."
        assert len(compared.new) == 1 and compared.changed == []  # a is as it was handed in; only b differs
        store, again, cfg = read_as(ws, store, items, t2, NOW + timedelta(hours=4))
        assert (again.new, again.changed, again.removed) == ([], [], [])
        assert len(store.read().list("request")) == before + 2  # b, and the "used this copy" change's own record
    finally:
        store.close()


def test_undo_puts_the_old_mark_back_and_the_next_read_is_again_an_older_copy(tmp_path):
    from engine import watch
    from engine.applier import undo

    ws, store, cfg, (t3, t2), _, _ = _older_world(tmp_path, V3[0]["text"])
    try:
        changeset = _accept(store, cfg)
        undo(store, changeset)
        source = cfg.watch.sources[0]
        assert watch.older_copy(store.read(), source) is not None
        store, again, cfg = read_as(ws, store, V2, t2, NOW + timedelta(hours=3))
        assert again.note == "The source served an older copy; nothing compared."
        assert (again.new, again.changed, again.removed) == ([], [], [])
    finally:
        store.close()


def test_the_person_alone_may_accept_and_only_for_a_source_that_is_serving_an_older_copy(tmp_path):
    from engine.applier import apply_as_person
    from engine.storage import StoreError

    ws, store, cfg, _, _, _ = _older_world(tmp_path, V3[0]["text"])
    try:
        with pytest.raises(StoreError):
            apply_as_person(store, cfg, [{"op": "watch.accept_copy", "source": "nothing-here"}], "No such source")
        _accept(store, cfg)
        with pytest.raises(StoreError):
            _accept(store, cfg)  # already accepted: it isn't serving an older copy any more
        from engine.ops import PERSON_ONLY_OPS

        assert "watch.accept_copy" in PERSON_ONLY_OPS
    finally:
        store.close()
