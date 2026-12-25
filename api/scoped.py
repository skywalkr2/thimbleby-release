"""Every read the app answers runs in a read scope: one snapshot of the database and one memo for the whole request.

The scope is kept by the thread, so it has to open on the thread that runs the endpoint: a sync endpoint runs in the
server's worker pool, not on the thread that routes the request, so the router wraps the endpoint itself (a
middleware would open it on the wrong thread). An endpoint that is `async` runs on the event loop's one thread, shared
by every request, so it is left as it is. So is a read that waits on an outside service (`waits_outside`): it would
hold the one slot heavy reads share, and the worker's steps, for as long as that service takes to answer."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Coroutine
from contextlib import nullcontext
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

from api.first_screen import FIRST_SCREEN_PATHS
from engine import gc_policy, screen_priority
from engine.read_limiter import limiter
from engine.storage import Store

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

#: The request header a page sets on a read it started by itself (the refresh after a stream event), and its value.
#: Such a read is not a person's activity, so it does not hold the worker back; it changes nothing about access.
BACKGROUND_READ_HEADER = "X-Thimbleby-Read"
BACKGROUND_READ_VALUE = "background"


_WAITS_OUTSIDE = "waits_outside"


def waits_outside[F: Callable[..., Any]](endpoint: F) -> F:
    """Mark an endpoint, read or write, whose answer waits on something outside the app (a mailbox, an AI service, a
    program that reads a file). A read marked so takes no read turn, holds no worker step and keeps no snapshot of the
    database open while it waits, so a slow service never delays another screen's read. The page's client gives the
    call to every endpoint marked so its long wait (`slow` and `slowSend`). Written below the route's own decorator."""
    setattr(endpoint, _WAITS_OUTSIDE, True)
    return endpoint


def read_scoped(store: Store | None) -> type[APIRoute]:
    """A route class for `APIRouter(route_class=...)`: a GET endpoint (not `async`) runs inside `store.read_scope()`,
    unless it is marked `waits_outside`; a POST, PUT, PATCH or DELETE endpoint (not `async`) is marked as screen
    activity and opens no read scope."""

    if store is None:  # a router built with no store (a test of one route's refusal) has nothing to scope
        return APIRoute

    class ScopedRoute(APIRoute):
        pauses_collector = False
        marks_write = False

        def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
            methods = set(kwargs.get("methods") or ())
            if methods & WRITE_METHODS and not asyncio.iscoroutinefunction(endpoint):
                # A person's save is screen activity too, but it opens no read scope and takes no read turn.
                self.marks_write = True
            outside = getattr(endpoint, _WAITS_OUTSIDE, False)
            if "GET" in methods and not outside and not asyncio.iscoroutinefunction(endpoint):
                inner = endpoint

                @functools.wraps(inner)
                def scoped(*args: Any, **kw: Any) -> Any:
                    with store.read_scope():
                        return inner(*args, **kw)

                endpoint = scoped
                self.pauses_collector = True
            super().__init__(path, endpoint, **kwargs)
            self.first_screen = self.path_format in FIRST_SCREEN_PATHS

        def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
            handler = super().get_route_handler()
            if self.marks_write and not self.pauses_collector:

                async def saving(request: Request) -> Response:
                    # A save counts as screen activity: no worker step starts during it or in the quiet window after.
                    with screen_priority.answering():
                        return await handler(request)

                return saving
            if not self.pauses_collector:
                return handler

            async def paused(request: Request) -> Response:
                # The worker's steps wait while the answer is being made (`engine/screen_priority.py`), unless the page
                # marked the read as its own background refresh. A heavy read waits for the heavy read before it
                # (`engine/read_limiter.py`), a first-screen read ahead of the others in line; then the whole answer,
                # building its JSON included, is made with the cycle collector paused.
                kind = self.path_format + "?" + "&".join(sorted(set(request.query_params.keys())))
                background = request.headers.get(BACKGROUND_READ_HEADER) == BACKGROUND_READ_VALUE
                with nullcontext() if background else screen_priority.answering():
                    async with limiter.read(kind, self.first_screen):
                        with gc_policy.reading():
                            return await handler(request)

            return paused

    return ScopedRoute
