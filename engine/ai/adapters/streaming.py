"""Asking for an answer and reading it as the service writes it, for the HTTP adapters.

Two waits apply. Until the answer starts, the account may be silent for as long as the call has (`first_part_by`, else
the task's deadline, which is the AI step's time allowance): a model that thinks first, one that loads first, and a
service that sends the whole answer at once all look the same until then. Once the first words have come, the
account's own wait (`timeout_seconds`) is the longest silence between two parts, so a long answer that keeps coming is
never cut off and one that broke off is noticed soon; the deadline is the overall cap. With no deadline, the account's
wait applies throughout. Connecting has a short limit of its own (`connect_seconds`).

A service may refuse one of the request fields that only say how the answer is sent (`OPTIONAL_FIELDS`). The request is
then sent once more without it, and the answer says which were left out, so the caller can keep that for the account
(`engine/ai/sent_fields.py`).
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from typing import Any

import httpx

from engine.ai.task import AiError, AiTask

#: How long to wait for the connection when an account's settings don't say.
CONNECT_SECONDS = 10.0
#: The request fields that only say how the answer is sent, in the order a refused request is sent again without them.
OPTIONAL_FIELDS = ("stream_options", "stream")
#: The statuses a service answers a request with when it refuses something in it.
REFUSED_REQUEST = (400, 422)
#: A finish that says the answer broke off at the service.
BROKE_OFF = "error"


def wait_limits(settings: Any) -> httpx.Timeout:
    """The waits of a client for this account: the connection, and the longest silence while reading or sending."""
    silence = float(settings.timeout_seconds)
    connect = float(getattr(settings, "connect_seconds", CONNECT_SECONDS))
    return httpx.Timeout(silence, connect=min(connect, silence))


def streams(settings: Any) -> bool:
    """Whether the account asks for its answers as they are written."""
    return bool(getattr(settings, "stream", True))


def call_limits(settings: Any, task: AiTask) -> httpx.Timeout:
    """The waits of one call until its answer starts, whether or not it is asked for as it is written: what the call
    has left (the account's own wait when it has no deadline)."""
    limits = wait_limits(settings)
    ends = task.deadline if task.first_part_by is None else task.first_part_by
    first = float(settings.timeout_seconds) if ends is None else max(1.0, ends - time.monotonic())
    return httpx.Timeout(limits.write, connect=limits.connect, read=first, pool=limits.pool)


def too_slow(settings: Any, err: httpx.TimeoutException, waited: float) -> AiError:
    """A wait that ran out, in plain words: the connection wasn't taken, or nothing came for the `waited` seconds."""
    if isinstance(err, (httpx.ConnectTimeout, httpx.PoolTimeout)):
        seconds = float(getattr(settings, "connect_seconds", CONNECT_SECONDS))
        return AiError("timeout", f"the service didn't take the connection in {seconds:g} seconds", longer_helps=False)
    return nothing_came(waited)


def nothing_came(seconds: float) -> AiError:
    shown = round(seconds) if seconds >= 10 else round(seconds, 1)
    return AiError("timeout", f"nothing came from the service for {shown:g} seconds")


def past_deadline() -> AiError:
    """An answer still coming when the AI step's time allowance ran out."""
    return AiError("timeout", "the answer was still coming when the AI step's time allowance ran out")


def broke_off(why: Any = None) -> AiError:
    """An answer the service ended with an error of its own: what came before it is never an answer."""
    said = why.get("message") if isinstance(why, dict) else why
    more = f": {said}" if isinstance(said, str) and said.strip() else ""
    return AiError("provider_down", f"the service ended its answer with an error{more}")


def is_event_stream(response: httpx.Response) -> bool:
    """Whether the service is sending the answer as it is written (server-sent events)."""
    return response.headers.get("content-type", "").split(";")[0].strip().lower() == "text/event-stream"


class Silence:
    """Watches one answer while it is read, and ends the connection when a wait has run out, which ends the read. The
    connection's own limit is set once, for the wait before the answer starts, and each part starts it again; so a
    second thread keeps the call's real limits: until the first words the time they must have come by, and from then
    on the account's wait between two parts, never past the deadline."""

    def __init__(self, response: httpx.Response, settings: Any, task: AiTask, *, began: float, whole: bool = False):
        self.response, self.began, self.deadline = response, began, task.deadline
        self.wait = float(settings.timeout_seconds)
        # An answer that comes in one piece has started; how long the rest may take is the deadline's to say.
        self.first_by = task.deadline if whole or task.first_part_by is None else task.first_part_by
        self.ended: AiError | None = None
        self._going = False
        self._heard = time.monotonic()
        self._over = threading.Event()

    def __enter__(self) -> Silence:
        threading.Thread(target=self._watch, name="ai-answer-silence", daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._over.set()

    def started(self) -> None:
        """The answer's first words have come."""
        self._going = True

    def heard(self) -> None:
        self._heard = time.monotonic()

    def _ends(self) -> float:
        """When the answer is given up on, as things stand."""
        if not self._going and self.first_by is not None:
            return self.first_by
        silent = self._heard + self.wait
        return silent if self.deadline is None else min(silent, self.deadline)

    def _watch(self) -> None:
        read = self.response.num_bytes_downloaded
        while True:
            # Looked at again at least once a wait: the answer may start while the longer limit is being waited for.
            if self._over.wait(max(0.0, min(self._ends() - time.monotonic(), self.wait))):
                return
            now = time.monotonic()
            if self.response.num_bytes_downloaded != read:  # part of a long line came, which is no silence
                read, self._heard = self.response.num_bytes_downloaded, max(self._heard, now - self.wait / 10)
            if now < self._ends():
                continue
            if self._going and self.deadline is not None and now >= self.deadline:
                self.ended = past_deadline()
            else:
                self.ended = nothing_came(self.wait if self._going or self.first_by is None else now - self.began)
            break
        stream = self.response.extensions.get("network_stream")
        open_socket = stream.get_extra_info("socket") if stream is not None else None
        if open_socket is not None:
            _end(open_socket)


def _end(open_socket: socket.socket) -> None:
    """End a connection another thread is waiting on, so that its wait ends now. Shutting it down wakes the wait on most
    systems; on Windows only closing it does. It is taken out of its object first, so nothing closes it twice."""
    with suppress(OSError):  # already closed by the other side
        socket.socket.shutdown(open_socket, socket.SHUT_RDWR)
    if sys.platform == "win32":
        with suppress(OSError):
            socket.close(open_socket.detach())


def _read_whole(response: httpx.Response, silence: Silence) -> None:
    """Read an answer that comes in one piece."""
    try:
        response.read()
    except httpx.TransportError:
        if silence.ended is None:
            raise
    if silence.ended is not None:
        raise silence.ended


def events(response: httpx.Response, silence: Silence) -> Iterator[tuple[str, str]]:
    """The answer's events as (event name, data), in order. Raises a timeout once the deadline has passed between two
    lines, or when `silence` ended the read; the reader tells `silence` when the answer has started."""
    name, data = "", []
    try:
        for line in response.iter_lines():
            silence.heard()
            if silence.ended is not None:
                raise silence.ended
            if silence.deadline is not None and time.monotonic() > silence.deadline:
                raise past_deadline()
            if not line:
                if data:
                    yield name, "\n".join(data)
                name, data = "", []
                continue
            if line.startswith(":"):
                continue  # a comment, sent to keep the connection open
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
    except httpx.TransportError:
        if silence.ended is not None:
            raise silence.ended from None
        raise
    if silence.ended is not None:
        raise silence.ended
    if data:
        yield name, "\n".join(data)


def ask[Answer](
    client: httpx.Client,
    path: str,
    body: dict[str, Any],
    settings: Any,
    task: AiTask,
    *,
    refused: Callable[[httpx.Response], AiError],
    streamed: Callable[[httpx.Response, Silence], Answer],
    whole: Callable[[httpx.Response], Answer],
    broken: Callable[[httpx.TransportError], AiError],
) -> tuple[Answer, tuple[str, ...]]:
    """Send one request and read its answer, whichever way it comes, with the optional fields the service refused and
    the answer came without. A request refused for no reason the adapter knows (`refused` says "other") is sent once
    more without each optional field it carries, unless the account is known to take them (`fields_settled`)."""
    left_out: tuple[str, ...] = ()
    while True:
        limits, began = call_limits(settings, task), time.monotonic()
        try:
            with client.stream("POST", path, json=body, timeout=limits) as response:
                if response.status_code < 400:
                    whole_piece = not is_event_stream(response)
                    with Silence(response, settings, task, began=began, whole=whole_piece) as silence:
                        if not whole_piece:
                            return streamed(response, silence), left_out
                        _read_whole(response, silence)
                    return whole(response), left_out
                response.read()
                err = refused(response)
        except httpx.TimeoutException as late:
            raise too_slow(settings, late, limits.read or 0.0) from None
        except httpx.TransportError as failed:
            raise broken(failed) from None
        again = err.kind == "other" and response.status_code in REFUSED_REQUEST and not task.fields_settled
        extra = next((f for f in OPTIONAL_FIELDS if f in body), None) if again else None
        if extra is None:
            err.without_fields = bool(left_out)
            raise err
        body = {k: v for k, v in body.items() if k != extra}
        left_out = (*left_out, extra)
