"""The reads Today's first screen is drawn from, listed in one place.

The page's heading, its count, its lines and its empty or all-clear state wait for these and for nothing else
(`web/src/lib/today.ts`: `useQueue`, `useTodayCount`, `useTodayReadsPending`; `setup-next.ts`; `ai-ready.ts`):
the queue, the lines the add-ons add, the account problems, whether reminders have stopped, the stages' tasks, the
acts that need a look, the setup's next step, the status (whether an AI account is set up) and who the person is. The
menu's counts, the brief, the week ahead, the setup cards and the other cards beside the queue are drawn after, and do
not belong here.

The limiter (`engine/read_limiter.py`) puts these reads ahead of every other read waiting for its slot; a heavy one
still takes the slot, so they never crowd each other out.
A path is the route's own, as FastAPI writes it, with no query."""

from __future__ import annotations

FIRST_SCREEN_PATHS: frozenset[str] = frozenset(
    {
        "/api/today/queue",
        "/api/plugin-today",
        "/api/watch/account-health",
        "/api/reminders/where",
        "/api/stages/records",
        "/api/stages/ready",
        "/api/stages/requests",
        "/api/acts",
        "/api/setup",
        "/api/status",
        "/api/me",
    }
)
