"""The requests loop works through a long queue in bounded turns, and only a step that stops moving is a stall (G-01,
S-0880, Batch 1B). Build 79 said "nothing is running until you restart" while notes completed: a pass that drained a
long queue was counted as stuck once it was older than the whole-pass deadline. Synthetic queues, the stand-in for the
work itself, and a clock the test moves; no AI call is made."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

import engine.worker as worker_module
from engine.storage import WriteContext
from engine.worker import requeue_interrupted
from tests.test_silent_stops import env, hand, worker_of  # noqa: F401 - the shared fixture

STEP_SECONDS = 10.0  # each synthetic request takes this long on the test's clock
_DONE = WriteContext(actor="engine", trust="trusted", op="test")


class Drain:
    """A worker on the test's clock, whose requests take `STEP_SECONDS` each and are recorded in the order run."""

    def __init__(self, env, monkeypatch):  # noqa: F811
        self.env = env
        self.ws, self.cfg, self.store, self.clock = env
        self.worker = worker_of(env)
        self.mono = [1000.0]
        self.worker.monotonic = lambda: self.mono[0]
        self.worker._awake_seen = self.mono[0]  # else the change of clock can look like a sleep
        self.worker._loop_threads["requests"] = threading.current_thread()  # the loop under test is alive
        self.ran: list[str] = []
        self.seen: list[tuple[str, object]] = []  # (request, the stuck time seen while it ran)
        self.during: dict[int, object] = {}  # after the n-th request, something to do (hand in a note)
        monkeypatch.setattr(worker_module, "process", self.process)

    def wait(self, seconds: float) -> None:
        """Time that passes with the computer awake: the watchdog looks at the clock all the while, as in the app."""
        ends = self.mono[0] + seconds
        while self.mono[0] < ends:
            self.mono[0] = min(ends, self.mono[0] + self.worker.WATCHDOG_CHECK_SECONDS)
            self.worker.awake()

    def process(self, ws, store, cfg, router, request_id, now=None, started=None, **_how):
        self.ran.append(request_id)
        self.seen.append((request_id, self.worker.stuck_since(self.mono[0])))
        with store.transaction() as tx:
            current = tx.get("request", request_id)
            tx.update("request", request_id, {"state": "done"}, _DONE, read_version=current.version)
        self.wait(STEP_SECONDS)
        self.clock.move(seconds=STEP_SECONDS)
        if (todo := self.during.pop(len(self.ran), None)) is not None:
            todo()

    def turn(self) -> int:
        """One pass of the requests loop, as the loop runs it."""
        before = len(self.ran)
        self.worker._guarded("requests", "processing requests", self.worker._request_pass)
        return len(self.ran) - before

    def drain(self) -> list[int]:
        turns = [self.turn()]
        while self.worker.more_queued:
            turns.append(self.turn())
        return turns


@pytest.fixture
def drain(env, monkeypatch):  # noqa: F811
    return Drain(env, monkeypatch)


def queue(drain: Drain, count: int) -> list[str]:
    return [hand(drain.env, f"Synthetic note {n}: ring the printer about proof {n}.") for n in range(count)]


def test_a_healthy_drain_longer_than_the_deadline_is_never_stuck_and_its_passes_stay_short(drain):
    """A queue that takes far longer than the whole-pass deadline to drain, every request moving on in seconds, is
    never shown as stuck, and the requests loop's pass is bounded by its turn, never by the queue."""
    count = int(drain.cfg.steward.job_deadline_minutes * 60 / STEP_SECONDS) + 30  # past the deadline
    made = queue(drain, count)
    turn = drain.cfg.steward.requests_turn_seconds
    longest = [0.0]

    def look() -> None:
        state = next(s for s in drain.worker.loop_states(drain.mono[0]) if s["loop"] == "requests")
        longest[0] = max(longest[0], state["pass_seconds"] or 0.0)
        assert not state["stalled"] and not state["over_deadline"] and state["alive"]

    drain.during = {n: look for n in range(1, count + 1)}
    turns = drain.drain()
    assert sorted(drain.ran) == sorted(made) and len(drain.ran) == count  # each once, all of them
    assert all(stuck is None for _, stuck in drain.seen)
    assert len(turns) > 1 and max(turns) <= turn / STEP_SECONDS + 1
    assert longest[0] <= turn + STEP_SECONDS
    assert count * STEP_SECONDS > drain.cfg.steward.job_deadline_minutes * 60
    assert drain.worker.more_queued is False


def test_a_persons_note_handed_in_during_a_drain_runs_next_whatever_the_turn(drain):
    """Turns keep the order of work: background work handed in first, then the person's own note mid-drain; the note
    runs as the next step, not after the rest of the queue or the turn."""
    from engine.intake import hand_in

    background = queue(drain, 20)
    with drain.store.transaction() as tx:  # make them background work, behind the person's own
        for rid in background:
            current = tx.get("request", rid)
            tx.update("request", rid, {"origin": "input"}, _DONE, read_version=current.version)
    mine: list[str] = []
    drain.during = {
        8: lambda: mine.append(
            hand_in(drain.ws, drain.store, note="", pasted="Mine: call the venue.", now=drain.clock()).request
        )
    }
    drain.drain()
    assert drain.ran.index(mine[0]) == 8
    assert sorted(drain.ran) == sorted([*background, *mine])


def test_a_stop_between_turns_loses_nothing_and_the_next_start_finishes_the_queue(drain, env, monkeypatch):  # noqa: F811
    """A turn's end is a point the queue can stop at and resume from: a new worker on the same store runs what was
    left, and nothing already done runs again."""
    made = queue(drain, 15)
    drain.turn()
    first = list(drain.ran)
    assert drain.worker.more_queued and 0 < len(first) < len(made)
    again = Drain(env, monkeypatch)  # a new start of the app on the same workspace
    again.drain()
    assert not set(first) & set(again.ran)
    assert sorted(first + again.ran) == sorted(made)


def test_a_step_that_stops_moving_is_the_one_stuck_state_and_it_clears_when_the_step_moves_on(drain):
    """A step running past the check-in limit, its thread alive, is the stall: shown as stuck on the status and on
    Today. It clears by itself when the step ends and the loop moves on."""
    queue(drain, 3)
    limit = drain.cfg.steward.background_stuck_after_minutes * 60
    stalled: list[object] = []

    def hang() -> None:  # the second request takes past the check-in limit
        drain.wait(limit + 60)
        stalled.append(drain.worker.stuck_since(drain.mono[0]))
        state = next(s for s in drain.worker.loop_states(drain.mono[0]) if s["loop"] == "requests")
        stalled.append(state["stalled"])

    drain.during = {1: hang}
    drain.drain()
    assert stalled[0] is not None and stalled[1] is True
    assert drain.worker.stuck_since(drain.mono[0]) is None  # it moved on
    assert len(drain.ran) == 3


def test_a_stall_that_only_a_restart_clears_repeats_no_finished_request(drain, env, monkeypatch):  # noqa: F811
    """A step that never ends stalls the loop; the person's Restart now starts a new process, which puts the request
    that was running back in the queue once and runs only it and what was still queued: nothing done runs again."""
    made = queue(drain, 4)
    release = threading.Event()
    stuck_on: list[str] = []

    def never_ends(ws, store, cfg, router, request_id, now=None, started=None, **_how):
        if len(drain.ran) == 2:
            stuck_on.append(request_id)
            with store.transaction() as tx:
                current = tx.get("request", request_id)
                tx.update("request", request_id, {"state": "running"}, _DONE, read_version=current.version)
            release.wait(30)  # the hung step: never returns while the app runs
            return
        Drain.process(drain, ws, store, cfg, router, request_id, now, started)

    monkeypatch.setattr(worker_module, "process", never_ends)
    loop = threading.Thread(target=drain.turn, daemon=True)
    drain.worker._loop_threads["requests"] = loop
    loop.start()
    try:
        for _ in range(200):
            if stuck_on:
                break
            release.wait(0.05)
        drain.wait(drain.cfg.steward.background_stuck_after_minutes * 60 + 60)
        assert drain.worker.stuck_since(drain.mono[0]) is not None  # the one actionable state
        # The restart: a new process puts back what the stop left running, then works through the queue.
        queued, held = requeue_interrupted(drain.store)
        assert queued == stuck_on and held == []
        after = Drain(env, monkeypatch)
        after.drain()
        assert after.ran[0] == stuck_on[0]
        assert sorted(drain.ran + after.ran) == sorted(made)
        assert not set(drain.ran) & set(after.ran)
    finally:
        drain.worker._stop.set()
        release.set()
        loop.join(5)


def test_a_requests_sorting_is_tried_once_per_drain_never_once_per_turn(drain, monkeypatch):
    """Mail waiting for its sorting while the accounts can't sort it stays marked; across the many turns of a long
    drain its sorting is tried once, not again at every turn."""
    made = queue(drain, 12)
    waiting = made[0]
    with drain.store.transaction() as tx:
        current = tx.get("request", waiting)
        tx.update("request", waiting, {"sort_pending": True}, _DONE, read_version=current.version)
    tried: list[set[str]] = []
    monkeypatch.setattr(drain.worker, "sort_pending_mail", lambda now, only=None: tried.append(set(only or ())))

    def still_marked(ws, store, cfg, router, request_id, now=None, started=None, **_how):
        if request_id == waiting:  # the sorting couldn't run: the request stays queued and marked
            return
        Drain.process(drain, ws, store, cfg, router, request_id, now, started)

    monkeypatch.setattr(worker_module, "process", still_marked)
    turns = drain.drain()
    assert len(turns) > 1
    assert [only for only in tried if waiting in only] == [{waiting}]
    assert waiting not in drain.ran and len(drain.ran) == len(made) - 1


def test_the_status_carries_each_loops_state_apart(drain):
    """Liveness, progress, a pass's duration and a stall are separate fields, read by the screens and the proofs."""
    drain.worker._beats["requests"] = drain.mono[0] - 5
    drain.worker._pass_started["requests"] = drain.mono[0] - 40
    drain.worker._doing["requests"] = "processing request R-1 (notes)"
    state = next(s for s in drain.worker.loop_states(drain.mono[0]) if s["loop"] == "requests")
    assert state == {
        "loop": "requests",
        "alive": True,
        "doing": "processing request R-1 (notes)",
        "step_seconds": 5.0,
        "pass_seconds": 40.0,
        "over_deadline": False,
        "stalled": False,
    }
    assert timedelta(seconds=state["pass_seconds"]) < timedelta(minutes=drain.cfg.steward.job_deadline_minutes)


def test_a_jobs_pass_reading_many_sources_moves_on_with_each_and_is_never_stalled(drain, monkeypatch):
    """A jobs pass that reads many sources, older-mail slices and a signed-in account's sources, each a few minutes on
    the test's clock: the pass runs far past the check-in limit, but each read is its own step, so nothing stalls."""
    from types import SimpleNamespace

    import engine.reading_lane as reading_lane
    import engine.sign_in_sources as sign_in_sources
    import engine.watch as watch

    worker = drain.worker
    worker._loop_threads["jobs"] = threading.current_thread()
    limit = drain.cfg.steward.background_stuck_after_minutes * 60
    each = limit * 0.4  # one read takes less than the limit; the pass takes many times it
    seen: list[object] = []

    def slow(*_args, **_kwargs):
        drain.wait(each)
        seen.append(worker.stuck_since(drain.mono[0]))
        return SimpleNamespace(new=[], changed=[], removed=[], taken_in=[], outcome="read")

    def slices(ws, store, cfg, now, router=None, stop=None, beat=None):
        for n in range(4):
            beat(f"reading older mail of source {n}")
            slow()
        return [], False

    monkeypatch.setattr(watch, "due", lambda store, cfg, now: [f"source-{n}" for n in range(6)])
    monkeypatch.setattr(watch, "refresh", slow)
    monkeypatch.setattr(reading_lane, "run_slices", slices)
    monkeypatch.setattr(sign_in_sources, "sources_of_account", lambda cfg, s, a: ["mail-1", "mail-2", "mail-3"])
    worker._accounts_to_read = [("sign-in", "rowan@example.com")]
    worker._guarded("jobs", "scheduled jobs", worker._jobs_pass)
    assert len(seen) == 3 + 6 + 4  # every read ran
    assert all(stuck is None for stuck in seen)
    assert each * len(seen) > limit * 3  # the pass itself ran far past the limit


def test_held_sorting_runs_again_when_its_accounts_return_and_never_at_every_turn_or_pass(drain, monkeypatch):
    """Mail whose sorting its accounts couldn't take (paused, at a limit, none) stays held across the turns of a long
    drain and the idle passes after it, with no attempt while nothing changed; the turn after its accounts return, its
    sorting runs again, without waiting for the drain to end."""
    made = queue(drain, 30)
    waiting = made[0]
    with drain.store.transaction() as tx:
        current = tx.get("request", waiting)
        tx.update("request", waiting, {"sort_pending": True}, _DONE, read_version=current.version)
    eligibility = ["paused"]
    monkeypatch.setattr(drain.worker, "_sort_eligibility", lambda: (eligibility[0],))
    sorted_ok = [False]
    tried: list[float] = []

    def sort(now, only=None):
        if waiting in (only or ()):
            tried.append(drain.mono[0])
            if eligibility[0] == "back":  # its account takes it: the sorting answers and the mark is cleared
                sorted_ok[0] = True
                with drain.store.transaction() as tx:
                    current = tx.get("request", waiting)
                    tx.update("request", waiting, {"sort_pending": False}, _DONE, read_version=current.version)

    monkeypatch.setattr(drain.worker, "sort_pending_mail", sort)

    def held_unless_sorted(ws, store, cfg, router, request_id, now=None, started=None, **_how):
        if request_id == waiting and not sorted_ok[0]:
            return  # still marked: it waits for its sorting
        Drain.process(drain, ws, store, cfg, router, request_id, now, started)

    monkeypatch.setattr(worker_module, "process", held_unless_sorted)
    drain.during = {12: lambda: eligibility.__setitem__(0, "back")}  # the account returns mid-drain
    drain.turn()  # the first turn: the sorting is tried once and held
    assert len(tried) == 1 and drain.worker.more_queued
    drain.drain()
    assert len(tried) == 2  # tried again once, after the account came back, not at every turn
    assert waiting in drain.ran and sorted_ok[0]
    assert drain.ran.index(waiting) < len(made) - 1  # within the drain, not after it ended

    # With nothing changed, idle passes after a drain try nothing again until the safety wait has passed.
    eligibility[0] = "paused again"
    other = queue(drain, 1)[0]
    with drain.store.transaction() as tx:
        current = tx.get("request", other)
        tx.update("request", other, {"sort_pending": True}, _DONE, read_version=current.version)
    sorted_ok[0] = False
    waiting = other
    drain.drain()
    before = len(tried)
    for _ in range(5):  # five idle passes, a second apart
        drain.mono[0] += 1
        drain.turn()
    assert len(tried) == before
    drain.wait(drain.worker.SORT_RETRY_SECONDS)
    drain.turn()
    assert len(tried) == before + 1  # an hour passed with nothing visible changing: tried once more


def test_the_held_sortings_eligibility_follows_pauses_and_account_settings(drain):
    """What decides a held sorting's retry is read from the app's own state, with no AI call: a pause set or lifted,
    and a change to the account settings, each change it."""
    from engine.ai.pauses import Pauses, pauses_path

    first = drain.worker._sort_eligibility()
    pauses = Pauses(pauses_path(drain.store), now=drain.clock)
    pauses.pause("any-account", drain.clock() + timedelta(hours=2))
    paused = drain.worker._sort_eligibility()
    assert paused != first
    pauses.clear("any-account")
    assert drain.worker._sort_eligibility() == first
    settings = drain.ws.config_dir / "ai.yaml"
    settings.write_text(settings.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert drain.worker._sort_eligibility() != first
