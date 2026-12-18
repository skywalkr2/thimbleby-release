"""The narrow reads behind Today's queue, Changes, the people list and one person's memory (S-0834, S-1055, S-1056):
each gives the answer of the read it replaces, and the people screens read in a few statements however many people
there are. Names and ids come from the seeded workspace."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from engine import people_memory, titles
from engine.local_day import zone_of
from engine.names import People
from engine.record_page import open_count, open_counts
from engine.storage import Store, WriteContext
from engine.storage.store import whole_kind_read
from engine.workspace import Workspace, init_workspace
from tests.conftest import DEMO_A, DEMO_B
from tools.perf.seed import seed_workspace


@pytest.fixture(scope="module", params=["small", "made-up-a", "made-up-b"])
def seeded(request, tmp_path_factory):
    """A store and its settings on the small seed and on each fictional workspace with its history."""
    root = tmp_path_factory.mktemp(request.param) / "ws"
    if request.param == "small":
        seed_workspace(root, "small")
        ws = Workspace(root)
    else:
        ws = init_workspace(root, template=DEMO_A if request.param == "made-up-a" else DEMO_B, git=False, history=True)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    store = Store(ws.db_path, cfg=cfg)
    yield store, cfg
    store.close()


def _statements(store: Store, call) -> list[str]:
    seen: list[str] = []
    store._conn.set_trace_callback(seen.append)
    try:
        call()
    finally:
        store._conn.set_trace_callback(None)
    return [re.sub(r"\s+", " ", s) for s in seen if s.strip().upper() not in ("BEGIN", "ROLLBACK", "COMMIT")]


# ---- the people list (S-1055) ---------------------------------------------------------------------------------------


def test_the_open_work_of_everyone_at_once_is_what_each_persons_page_counts(seeded):
    store, cfg = seeded
    pm = cfg.workspace.user.person
    with store.read_scope():
        view = store.read()
        people = [p.id for p in view.list("person")]
        batched = open_counts(view, pm, people)
        assert set(batched) == set(people)
        for person in people:
            assert batched[person] == open_count(view, person, pm), person
    assert pm in batched and any(batched.values())


def test_a_promise_made_to_someone_or_a_reply_they_asked_for_is_open_with_them_too(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False, history=True)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        pm = cfg.workspace.user.person
        with store.transaction() as tx:
            others = [p.id for p in tx.list("person") if p.id != pm][:2]
            tx.create(
                "action",
                {"text": "A promise made to someone", "owners": [{"person": pm}], "promised_to": [others[0]]},
                _writer(),
            )
            tx.create(
                "action",
                {"text": "A reply someone asked for", "owners": [{"person": pm}], "asker": others[1]},
                _writer(),
            )
        with store.read_scope():
            view = store.read()
            batched = open_counts(view, pm, [pm, *others])
            for person in (pm, *others):
                assert batched[person] == open_count(view, person, pm)
            assert open_count(view, others[0], pm) >= 1 and open_count(view, others[1], pm) >= 1
    finally:
        store.close()


def _writer():
    return WriteContext(actor="pm", trust="trusted", op="test.open-counts")


def test_the_open_work_of_everyone_is_read_in_a_fixed_number_of_statements(seeded):
    store, cfg = seeded
    pm = cfg.workspace.user.person

    def counted() -> list[str]:
        def read() -> None:
            with store.read_scope():
                view = store.read()
                open_counts(view, pm, [p.id for p in view.list("person")])

        return _statements(store, read)

    statements = counted()
    assert len([s for s in statements if "kind='action'" in s or "kind='question'" in s]) <= 2, statements


# ---- one person's memory (S-1055) -----------------------------------------------------------------------------------


def _touches_by_hand(view, people, pm, person, here):
    """The mail touches as the whole list of snapshots gives them: the answer `_mail_touches` must keep."""
    found = []
    matcher = people_memory._Matcher(people)
    for snap in view.list("snapshot"):
        message = snap.data.get("message")
        if not message or snap.data.get("gone") or snap.data.get("deleted"):
            continue
        sender = message.get("sender")
        day = people_memory.local_day(message.get("received") or snap.data["seen_at"], here)
        if day is None or not sender:
            continue
        who = matcher.of(sender)
        kind = None
        if person in who:
            kind = "from"
        elif pm is not None and pm in who and any(person in matcher.of(p) for p in message.get("participants") or []):
            kind = "to"
        if kind is None:
            continue
        sources = people_memory._sources_by_item(view)
        record = sources.get((str(snap.data["source"]), str(snap.data["key"])))
        found.append(
            (
                people_memory.Touch(
                    kind, day, "source" if record else "snapshot", record or snap.id, snap.data["title"], True
                ),
                sender if kind == "from" else None,
            )
        )
    return found


def test_the_mail_touches_are_the_ones_the_whole_list_of_snapshots_gave(seeded):
    store, cfg = seeded
    pm = cfg.workspace.user.person
    here = zone_of(cfg)
    with store.read_scope():
        view = store.read()
        people = People(store, cfg)
        everyone = [p.id for p in view.list("person")]
        total = 0
        for person in everyone[:40]:
            narrow = people_memory._mail_touches(view, people, pm, person, here)
            assert narrow == _touches_by_hand(view, people, pm, person, here), person
            total += len(narrow)
    if view.has("snapshot") and total == 0 and len(everyone) > 40:
        pytest.fail("the small seed has mail but no person in it was touched")


def test_one_persons_mail_is_read_without_listing_the_snapshots_or_the_sources(seeded):
    store, cfg = seeded
    pm = cfg.workspace.user.person
    here = zone_of(cfg)
    with store.read_scope():
        person = store.read().list("person")[0].id
    people = People(store, cfg)

    def read() -> None:
        with store.read_scope():
            people_memory._mail_touches(store.read(), people, pm, person, here)

    statements = _statements(store, read)
    assert not [s for s in statements if whole_kind_read(s) == "snapshot"], statements
    assert not [s for s in statements if whole_kind_read(s) == "source"], statements


def test_a_fact_is_about_the_person_it_mentions_as_the_whole_list_of_names_says(seeded):
    store, cfg = seeded
    with store.read_scope():
        view = store.read()
        people = People(store, cfg)
        texts = [f.data["text"] for f in view.list("fact")[:30]] + ["Nothing about anyone here."]
        for person in [p.id for p in view.list("person")][:25]:
            for text in texts:
                assert people.mentions(text, person) == (person in people.mentioned_in(text))


# ---- Changes (S-1056) -----------------------------------------------------------------------------------------------


def test_what_a_set_of_changes_wrote_is_what_each_change_gave_alone(seeded):
    store, _ = seeded
    view = store.read()
    ids = sorted({e["changeset"] for e in view.ledger() if e["changeset"]})[:30] + ["CS-99999"]
    many = view.changes_of_many(ids)
    assert set(many) == set(ids)
    for changeset in ids:
        assert many[changeset] == view.changes_of(changeset), changeset
    assert many["CS-99999"] == []


def test_the_changes_of_many_are_a_search_on_the_index_of_a_changes_entries(seeded):
    store, _ = seeded
    view = store.read()
    ids = sorted({e["changeset"] for e in view.ledger() if e["changeset"]})[:30]
    seen: list[str] = []
    conn = store._conn
    conn.set_trace_callback(seen.append)
    try:
        view.changes_of_many(ids)
    finally:
        conn.set_trace_callback(None)
    selects = [s for s in seen if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + selects[0])]
    assert any("ledger_changeset" in row for row in plan), plan


def test_a_scope_that_read_many_changes_answers_each_from_what_it_read(seeded):
    store, _ = seeded
    ids = sorted({e["changeset"] for e in store.read().ledger() if e["changeset"]})[:20]

    def read() -> None:
        with store.read_scope():
            view = store.read()
            view.changes_of_many(ids)
            for changeset in ids:
                view.changes_of(changeset)

    selects = [s for s in _statements(store, read) if s.startswith("SELECT")]
    assert len(selects) == 1, selects


def test_the_skip_patterns_of_a_title_are_compiled_once_for_each_set_of_them():
    first = titles._compiled(("^hello", "^regards"))
    assert titles._compiled(("^hello", "^regards")) is first
    assert [p.pattern for p in first] == ["^hello", "^regards"]
    assert first[0].match("HELLO there")


# ---- a reconnect (S-1056) -------------------------------------------------------------------------------------------


def test_a_connection_that_only_needs_a_place_to_start_asks_for_the_ledgers_last_position(seeded):
    store, _ = seeded
    view = store.read()
    assert view.ledger_position() == view.changed_kinds(0)[0] == max((e["seq"] for e in view.ledger()), default=0)
    statements = _statements(store, lambda: store.read().ledger_position())
    assert len(statements) == 1
    plan = [row[3] for row in store._conn.execute("EXPLAIN QUERY PLAN " + statements[0])]
    assert not any(row.startswith("SCAN ledger") and "INDEX" not in row for row in plan), plan


def test_a_position_is_read_without_the_kinds_of_every_entry_since_the_beginning(seeded):
    store, _ = seeded
    statements = _statements(store, lambda: store.read().ledger_position())
    assert not any("DISTINCT" in s for s in statements), statements


# ---- reading newest first as far as needed --------------------------------------------------------------------------


def test_the_newest_first_read_gives_the_records_the_latest_read_gives_and_stops_when_the_caller_does(seeded):
    store, _ = seeded
    view = store.read()
    for kind, field in (("run", "started_at"), ("request", "created_at")):
        everything = view.list(kind)
        if not everything:
            continue
        wanted = len(everything)
        walked = list(view.newest_first(kind, field))
        assert [r.id for r in walked] == [r.id for r in view.latest(kind, field, wanted)]
        first_three = []
        for record in view.newest_first(kind, field):
            first_three.append(record.id)
            if len(first_three) == 3:
                break
        assert first_three == [r.id for r in walked[:3]]


def test_a_scope_says_when_it_holds_every_record_of_a_kind(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        assert not view.shared_loaded("changeset")
        view.shared_list("changeset")
        assert view.shared_loaded("changeset")
    assert not store.read().shared_loaded("changeset")


# ---- one person's memory narrows mail by what names them (S-1055) ----------------------------------------------


def test_mail_that_names_a_person_by_address_name_or_alias_is_kept_by_the_narrowed_read_whatever_its_case(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False, history=True)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    store = Store(ws.db_path, cfg=cfg)
    try:
        pm = cfg.workspace.user.person
        here = zone_of(cfg)
        with store.transaction() as tx:
            person = next(p for p in tx.list("person") if p.id != pm)
            tx.update(
                "person",
                person.id,
                {"how_to_reach": {"email": "Pat.Case@Example.com"}, "aliases": ["Patty Casey"]},
                _writer(),
                read_version=person.version,
            )
            name = tx.get("person", person.id).data["full_name"]
            senders = {
                "by address, other case": "pat.case@EXAMPLE.com",
                "by address with a name": '"Someone" <pat.case@example.com>',
                "by full name alone": f"  {name.upper()} ",
                "by alias alone": "patty   casey",
                "by an address nobody has": f"{name} <nobody-at-all@example.org>",
                "a stranger": "stranger@example.org",
            }
            for n, sender in enumerate(senders.values()):
                tx.create(
                    "snapshot",
                    {
                        "source": "feed-x",
                        "key": f"mail-{n}",
                        "title": f"Mail {n}",
                        "content_hash": f"{n:064d}",
                        "seen_at": "2026-12-01T10:00:00Z",
                        "message": {
                            "sender": sender,
                            "received": "2026-12-01T10:00:00Z",
                            "unread": False,
                            "participants": [sender],
                            "message_id": f"<m{n}@example.com>",
                        },
                    },
                    _writer(),
                )
            # Mail the person's own address sends the person's address, to the person alone.
            tx.create(
                "snapshot",
                {
                    "source": "feed-x",
                    "key": "mail-to",
                    "title": "To them",
                    "content_hash": f"{99:064d}",
                    "seen_at": "2026-12-02T10:00:00Z",
                    "message": {
                        "sender": "me@example.org",
                        "received": "2026-12-02T10:00:00Z",
                        "unread": False,
                        "participants": ["me@example.org", "Pat.Case@example.com"],
                        "message_id": "<to@example.com>",
                    },
                },
                _writer(),
            )
        with store.read_scope():
            view = store.read()
            people = People(store, cfg)
            marks = people_memory._marks_of(people.records[person.id])
            assert marks is not None and "pat.case@example.com" in marks
            narrow = people_memory._mail_touches(view, people, pm, person.id, here)
            assert narrow == _touches_by_hand(view, people, pm, person.id, here)
            assert len(narrow) >= 4, "mail that names the person by address, full name or alias is found"
    finally:
        store.close()


def test_a_person_whose_names_or_addresses_are_not_plain_text_has_every_snapshot_read():
    assert people_memory._marks_of(None) is None
    assert people_memory._marks_of({"full_name": "Zoë Ångström", "aliases": [], "how_to_reach": {}}) is None
    assert people_memory._marks_of({"full_name": "Al", "aliases": [], "how_to_reach": {}}) is not None
    assert people_memory._marks_of({"full_name": "A", "aliases": [], "how_to_reach": {}}) is None
    assert (
        people_memory._marks_of({"full_name": "Ann Lee", "aliases": [], "how_to_reach": {"email": "Á@x.example"}})
        is None
    )
    assert people_memory._marks_of({"full_name": "Ann Lee", "aliases": [], "how_to_reach": {}}) == ("ann",)


# ---- the requests Today's queue reads (S-0834) ----------------------------------------------------------------------


def test_the_requests_in_play_are_those_that_await_something_and_those_of_a_change(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        everything = view.requests_in_play()
        awaiting = view.requests_awaiting()
        assert [r.id for r in awaiting] == [
            r.id for r in everything if r.data["state"] != "done" or r.data.get("task") == "ask"
        ]
        rest = {r.id for r in everything} - {r.id for r in awaiting}
        assert rest == {r.id for r in view.list("request") if r.data.get("changeset") is not None} - {
            r.id for r in awaiting
        }
        for request in view.list("request"):
            found = view.request_in_play(request.id)
            assert (found is not None) == (request.id in {r.id for r in everything}), request.id
        assert view.request_in_play("REQ-none") is None


def test_the_changes_that_mention_held_are_every_change_with_a_held_step_and_no_more_than_the_text_holds(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        held = {c.id for c in view.list("changeset") if any(o.get("status") == "held" for o in c.data["ops"])}
        mentioned = view.shared_mentioning("changeset", '"held"')
        assert held <= {c.id for c in mentioned}
        assert [c.id for c in mentioned] == sorted((c.id for c in mentioned), key=lambda i: (int(i.split("-")[1]), i))


def test_the_sources_of_the_requests_of_one_origin_are_those_the_whole_list_gives(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        inplay = {r.id for r in view.requests_in_play()}
        for origin in ("pm", "input", "nobody"):
            expected = {
                r.data["source"]
                for r in view.list("request")
                if r.id in inplay and r.data.get("origin") == origin and r.data.get("source")
            }
            assert view.request_sources_of_origin(origin) == expected, origin


def test_a_run_apart_from_one_task_is_found_as_the_whole_list_finds_one(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        runs = view.list("run")
        for task in {r.data.get("task") for r in runs} | {"no-such-task"}:
            expected = any(r.data.get("outcome") == "ok" and r.data.get("task") != task for r in runs)
            assert view.exists_apart_from("run", {"outcome": "ok"}, "task", str(task)) == expected, task


def test_the_records_since_a_day_are_shared_and_are_what_the_plain_read_gives(seeded):
    store, _ = seeded
    with store.read_scope():
        view = store.read()
        runs = view.list("run")
        if not runs:
            pytest.skip("no runs")
        day = min(str(r.data["started_at"])[:10] for r in runs)
        assert [r.id for r in view.shared_since("run", "started_at", day)] == [
            r.id for r in view.since("run", "started_at", day)
        ]
        assert view.shared_since("run", "started_at", day)[0] is view.shared_since("run", "started_at", day)[0]


def test_a_projection_that_mentions_text_is_the_projection_of_the_records_that_hold_it(seeded):
    store, _ = seeded
    fields = ("title", "source")
    with store.read_scope():
        view = store.read()
        snapshots = view.list("snapshot")
        if not snapshots:
            pytest.skip("no snapshots")
        word = str(snapshots[0].data["title"]).split()[0].lower()
        held = {s.id for s in snapshots if word in json.dumps(s.data).lower()}
        assert held
        assert [row[0] for row in view.project("snapshot", fields, mentioning=(word,))] == sorted(
            held, key=lambda i: (int(i.split("-")[1]), i)
        )
        assert view.project("snapshot", fields, mentioning=()) == []


def test_the_held_lines_read_fewer_records_than_the_queue_they_come_from(seeded, monkeypatch):
    """What waits for the person's hours is found without the parts of the queue whose lines are never held (S-1182): on
    the same data it parses fewer records than the queue does, and gives the queue's own held count."""
    import json
    from datetime import UTC, datetime

    from engine.today_queue import _everything, held_by_side

    store, cfg = seeded
    ws = Workspace(Path(store.path).parent)  # the reads below take the workspace only for the folder of saved sources
    now = datetime(2026, 6, 1, 3, 0, tzinfo=UTC)
    parsed = {"n": 0}
    real = json.loads

    def counting(*args, **kwargs):
        parsed["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(json, "loads", counting)
    held: list = []
    parsed["n"] = 0
    _everything(ws, store, cfg, now, held_out=held)
    whole = parsed["n"]
    parsed["n"] = 0
    groups = held_by_side(ws, store, cfg, now)
    only = parsed["n"]
    assert sum(n for _, n, _ in groups) == len(held)
    assert only < whole, (only, whole)


def test_the_briefs_own_parts_list_no_whole_kind_of_facts_requests_or_to_dos(seeded):
    """The brief's facts, requested to-dos, dated lines and open to-dos read what they can use through the narrow reads,
    never the whole kind (S-1181)."""
    from datetime import UTC, datetime, timedelta

    from engine import brief
    from engine.storage.store import Tx

    store, cfg = seeded
    ws = Workspace(Path(store.path).parent)
    now = datetime(2026, 6, 1, 3, 0, tzinfo=UTC)
    listed: list[str] = []
    real = Tx.list

    def noting(self, kind, *args, **kwargs):
        listed.append(kind)
        return real(self, kind, *args, **kwargs)

    Tx.list = noting  # type: ignore[method-assign]
    try:
        with store.read_scope():
            day = brief._Day(ws, store, cfg, now, None)
            since = now - timedelta(days=2)
            brief._fact_lines(day, since)
            brief._requested_action_lines(day, since)
            brief._dated(day)
            day.open_actions()
            day.open_actions()
    finally:
        Tx.list = real  # type: ignore[method-assign]
    assert not {"fact", "request", "action"} & set(listed), sorted(set(listed))
