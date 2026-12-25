"""What the live stream tells an open screen to read again (design 6.28, S-1890): a change that wrote only records names
the kinds written, and what the app keeps outside the ledger (a setting, an account's pause) is never missed by it.
Names and ids come from the fixtures."""

from __future__ import annotations

import asyncio

from api.routes import build_router, change_news
from engine import outside_ledger
from engine.ai import measure
from engine.storage import WriteContext
from engine.worker import Events
from tests.test_add_todo import TEXT, api  # noqa: F401  (the fixture)
from tests.test_corrections import pm_of
from tests.test_run_record import _start as start_app
from tests.test_run_record import ws_cfg  # noqa: F401  (the fixture)


class Told:
    """An open screen: `news` is the one event it gets for everything that changed since it last looked."""

    def __init__(self, client, store):
        self.events, self.store = client.app.state.events, store
        self.seen, self.position = self.events.version, store.read().ledger_position()

    def news(self) -> dict:
        now = self.events.version
        found, self.position = change_news(self.events, self.store, self.seen, now, self.position)
        self.seen = now
        return found


def add(client, cfg) -> None:
    assert client.post("/api/todos", json={"text": TEXT, "owners": [pm_of(cfg)]}).status_code == 200


def everything(news: dict) -> bool:
    return news["kinds"] == [] and "families" not in news


def test_a_press_names_the_kinds_it_wrote_so_the_page_does_not_read_everything(api):  # noqa: F811
    client, store, cfg = api
    screen = Told(client, store)
    add(client, cfg)
    news = screen.news()
    assert "action" in news["kinds"] and not everything(news)


def test_a_setting_changed_beside_a_press_still_reads_everything(api):  # noqa: F811
    """S-1300: the change that names nothing is never narrowed by what was written at the same moment."""
    client, store, cfg = api
    screen = Told(client, store)
    screen.events.changed()  # a new version served, a restore, a setting taken in
    add(client, cfg)
    assert everything(screen.news())


def test_a_state_file_or_a_settings_file_changed_beside_a_record_reads_everything(api, monkeypatch):  # noqa: F811
    client, store, cfg = api
    private = store.path.parent / ".thimbleby-private-of-the-test"
    private.mkdir()

    def look():
        return store.read().ledger_position(), outside_ledger.stamp(private)

    monkeypatch.setattr(
        client.app.state.events, "_look", lambda: (store.read().ledger_position(), outside_ledger.stamp(private))
    )
    add(client, cfg)  # the look now knows the folder
    screen = Told(client, store)
    (private / "ai-refused.json").write_text("{}", encoding="utf-8")  # an account's pause, written while a request ran
    add(client, cfg)
    assert everything(screen.news())
    add(client, cfg)
    assert not everything(screen.news())  # told once, not at every press after it
    (private / "running.json").write_text("{}", encoding="utf-8")  # the app noting that it runs is no news
    add(client, cfg)
    assert not everything(screen.news())


def test_a_change_said_to_be_only_records_that_wrote_none_reads_everything(api):  # noqa: F811
    client, store, _cfg = api
    screen = Told(client, store)
    screen.events.wrote()
    assert everything(screen.news())


def test_records_already_told_with_the_event_before_leave_nothing_to_read(api):  # noqa: F811
    client, store, cfg = api
    screen = Told(client, store)
    add(client, cfg)
    screen.news()
    # The stream woke between a record's write and the word of it: its kinds went out with the event before.
    before = screen.events.version
    screen.events._tell(frozenset(), None)
    assert screen.events.touched_since(before) == set()
    assert screen.news()["families"] == []


def test_a_look_that_fails_is_told_as_touching_everything():
    answers = iter([(1, "a"), OSError("closing"), (2, "a"), (3, "a")])

    def look():
        found = next(answers)
        if isinstance(found, Exception):
            raise found
        return found

    events = Events(look)
    for expected in (None, None, set()):
        before = events.version
        events.wrote()
        assert events.touched_since(before) == expected


def test_the_first_press_after_a_real_start_reads_only_what_it_changed(ws_cfg):  # noqa: F811
    """What the start itself writes (the mark that the app is running, taken after the app is made; what was being
    measured when the last run stopped) is no change for the first press to tell, on a new workspace and on later
    starts."""
    ws, cfg = ws_cfg
    for _ in range(2):
        app, shut_down = start_app(ws, cfg)
        try:
            measure.interrupted(ws)  # the worker does this once as it starts
            events, store = app.state.events, app.state.store
            seen, position = events.version, store.read().ledger_position()
            with store.transaction() as tx:
                tx.create("person", {"full_name": "Someone New"}, WriteContext("test", "pm", "fixture"))
            events.wrote()
            news, _position = change_news(events, store, seen, events.version, position)
            assert not everything(news)
        finally:
            shut_down()


def test_a_new_date_or_an_undo_names_no_screen_it_leaves_as_it_was(api):  # noqa: F811
    """The sides count what is filed under them, the setup looks for a note handed in and a go to give, and the stage
    tasks are a stage's own: a to-do's date, its Undo and a request that only moved on change none of them. What does
    change one of them still names it (S-1977)."""
    client, store, cfg = api
    screen = Told(client, store)
    side, other = [p.id for p in store.read().list("project")][:2]

    def write(act) -> tuple:
        with store.transaction() as tx:
            record = act(tx)
        client.app.state.events.wrote()
        return record, set(screen.news().get("families", [])) & {"business", "setup", "stages/requests"}

    ctx = WriteContext("test", "pm", "fixture")
    at = {"created_at": "2026-10-20T14:00:00+00:00"}
    todo = {"text": TEXT, "owners": [{"person": pm_of(cfg)}], "status": "open", "project": side}
    made, told = write(lambda tx: tx.create("action", todo, ctx))
    assert told == {"business"}
    due, told = write(lambda tx: tx.update("action", made.id, {"due": "2026-11-02"}, ctx, read_version=1))
    assert told == set()
    moved, told = write(lambda tx: tx.update("action", made.id, {"project": other}, ctx, read_version=due.version))
    assert told == {"business"}
    _, told = write(lambda tx: tx.delete("action", made.id, ctx, read_version=moved.version))
    assert told == {"business"}

    note = {"task": "notes", "origin": "pm", "note": TEXT, "state": "review", **at}
    asked, told = write(lambda tx: tx.create("request", note, ctx))
    assert told == {"setup"}
    change = {"request": asked.id, "ops": [], "status": "applied", "trust": "trusted", **at}
    kept, _ = write(lambda tx: tx.create("changeset", change, ctx))
    filed, told = write(lambda tx: tx.update("request", asked.id, {"changeset": kept.id}, ctx, read_version=1))
    assert told == {"setup"}

    def undo(tx):
        tx.update("changeset", kept.id, {"status": "undone"}, ctx, read_version=1)
        return tx.update("request", asked.id, {"state": "done"}, ctx, read_version=filed.version)

    assert write(undo)[1] == set()

    stage = {"kind": "project", "record": side, "stage": "ready"}
    task = {"task": "example/check", "origin": "pm", "state": "queued", "stage_start": stage, **at}
    waiting, told = write(lambda tx: tx.create("request", task, ctx))
    assert "stages/requests" in told
    _, told = write(lambda tx: tx.delete("request", waiting.id, ctx, read_version=waiting.version))
    assert {"stages/requests", "setup"} <= told


def test_a_stream_opened_between_a_write_and_its_news_still_hears_what_was_written(api):  # noqa: F811
    """A tab takes the live stream up when another closes, and a press may be saved but not told of at that instant.
    The tabs had heard the last version, so the news that follows is all they get: it names what the press wrote."""
    client, store, cfg = api
    add(client, cfg)
    events = client.app.state.events
    with store.transaction() as tx:
        tx.create("person", {"full_name": "Someone New"}, WriteContext("test", "pm", "fixture"))
    seen, position = events.standing(store)
    assert seen == events.version
    events.wrote()
    news, _ = change_news(events, store, seen, events.version, position)
    assert "person" in news["kinds"] and "action" not in news["kinds"]


def test_what_the_apps_window_says_goes_out_on_the_stream_and_reads_nothing_again(api):  # noqa: F811
    """A word for the page in the app's window (a file it asked for didn't open) wakes the stream at once, as an event
    of its own, and no change is told with it (S-2411)."""
    client, store, _ = api
    events = client.app.state.events
    worker = client.app.state.worker
    routes = build_router(worker.ws, worker.cfg, store, events, worker).routes
    stream = next(r for r in routes if getattr(r, "path", "").endswith("/events") and "GET" in r.methods)

    async def heard():
        parts = (await stream.endpoint()).body_iterator
        first = await anext(parts)
        events.say("open-failed")
        return first, await anext(parts), await anext(parts)

    before = events.version
    first, word, after = asyncio.run(heard())
    assert "event: hello" in first
    assert word == "event: window\ndata: open-failed\n\n" and after == ": keep-alive\n\n"
    assert events.version == before
