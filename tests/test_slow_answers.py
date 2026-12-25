"""A long answer is not cut off while it keeps coming, and a silent account stops once as slow (S-1737, design 6.16).

Both HTTP adapters ask for the answer as it is written; the account's wait is the longest silence between two parts,
the AI step's allowance the overall cap. A small server on this computer stands in for the service: it sends the parts
of an answer with short gaps for longer than the account's wait, or one part and then nothing. No network is reached.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from engine.ai.adapters import ADAPTERS, GENERIC_ADAPTER
from engine.ai.task import AiError, AiTask
from engine.config.schema import ProviderSettings
from engine.setup import known_endpoints

#: The adapter for the common chat-completions interface, and the one for a service's own messages interface, named
#: from the catalog's claims so no service is named here.
CHAT = GENERIC_ADAPTER
MESSAGES = yaml.safe_load((Path(__file__).parent / "fixtures" / "ai" / "catalog-claims.yaml").read_text("utf-8"))[
    "native_adapter"
]["adapter"]
TASK = AiTask("notes", "Do it.", "Reference.", "Input.", {}, output="text")
#: The account's wait in these tests, in seconds; the server's gaps are well under it and its whole answer well over.
WAIT = 0.8
GAP = 0.1
PARTS = 12  # PARTS * GAP is half again WAIT, and a gap an eighth of it


def chat_parts(words: list[str]) -> list[str]:
    """A chat-completions answer as it is written: one event per word, then the finish and the counts, then done."""
    events = [json.dumps({"model": "m-served", "choices": [{"index": 0, "delta": {"content": w}}]}) for w in words]
    events.append(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
    events.append(json.dumps({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": len(words)}}))
    events.append("[DONE]")
    return [f"data: {e}\n\n" for e in events]


def message_parts(words: list[str]) -> list[str]:
    """A messages answer as it is written: the start with its input count, a thinking block that is left out, one text
    delta per word, the stop with its output count, and the end."""
    events = [
        ("message_start", {"type": "message_start", "message": {"model": "m-served", "usage": {"input_tokens": 11}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}}),
        ("content_block_delta", {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "x"}}),
        ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "text"}}),
        *(
            ("content_block_delta", {"type": "content_block_delta", "delta": {"type": "text_delta", "text": w}})
            for w in words
        ),
        ("ping", {"type": "ping"}),
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 8}},
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return [f"event: {name}\ndata: {json.dumps(body)}\n\n" for name, body in events]


class FakeService:
    """A service on this computer that sends each part of `parts` after `gap` seconds, or with `silent_after` set,
    sends that many parts and then nothing until the test ends; with `whole`, it sends that body at once after `gap`.
    It keeps the requests it took."""

    def __init__(self, parts: list[str], gap: float = GAP, silent_after: int | None = None, whole: str | None = None):
        self.parts, self.gap, self.silent_after, self.whole = parts, gap, silent_after, whole
        self.requests: list[dict] = []
        self.done = threading.Event()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # the test's output stays quiet
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length") or 0)
                service.requests.append(json.loads(self.rfile.read(length) or b"{}"))
                if service.whole is not None:  # the whole answer at once, after the gap
                    service.done.wait(service.gap)
                    body = service.whole.encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.end_headers()
                try:
                    for n, part in enumerate(service.parts):
                        if service.silent_after is not None and n >= service.silent_after:
                            service.done.wait(10)
                            return
                        service.done.wait(service.gap)
                        self.wfile.write(part.encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.done.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve() -> Iterator:
    made: list[FakeService] = []

    def start(parts: list[str], **kwargs) -> FakeService:
        made.append(FakeService(parts, **kwargs))
        return made[-1]

    yield start
    for service in made:
        service.close()


def account(adapter: str, base_url: str, **more) -> ProviderSettings:
    """An account with the test's short wait: the schema's own floor is for people, so it is set past validation."""
    settings = ProviderSettings.model_validate({"adapter": adapter, "base_url": base_url, "models": {"m": "m"}, **more})
    return settings.model_copy(update={"timeout_seconds": WAIT, "connect_seconds": 2})


WORDS = [f"word{n} " for n in range(PARTS)]


def test_a_chat_answer_that_keeps_coming_for_longer_than_the_wait_finishes_whole(serve):
    service = serve(chat_parts(WORDS))
    started = time.monotonic()
    result = ADAPTERS[CHAT](account(CHAT, service.url)).run(TASK, "m")
    assert time.monotonic() - started > 1.5 * WAIT, "the answer took longer than the wait, so the test proves it"
    assert result.text == "".join(WORDS) and result.model_served == "m-served" and not result.truncated
    assert (result.input_tokens, result.output_tokens) == (11, PARTS)
    sent = service.requests[0]
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}


def test_a_messages_answer_that_keeps_coming_for_longer_than_the_wait_finishes_whole(serve):
    service = serve(message_parts(WORDS))
    started = time.monotonic()
    result = ADAPTERS[MESSAGES](account(MESSAGES, service.url)).run(TASK, "m")
    assert time.monotonic() - started > 1.5 * WAIT
    assert result.text == "".join(WORDS), "the thinking is left out and every text part is kept"
    assert result.model_served == "m-served" and (result.input_tokens, result.output_tokens) == (11, 8)
    assert service.requests[0]["stream"] is True


@pytest.mark.parametrize(
    ("adapter", "cls", "parts"),
    [
        (CHAT, ADAPTERS[CHAT], chat_parts(WORDS)),
        (MESSAGES, ADAPTERS[MESSAGES], message_parts(WORDS)),
    ],
)
def test_an_account_silent_for_longer_than_its_wait_stops_once_as_too_slow(serve, adapter, cls, parts):
    service = serve(parts, silent_after=2)
    started = time.monotonic()
    with pytest.raises(AiError) as late:
        cls(account(adapter, service.url)).run(TASK, "m")
    assert late.value.kind == "timeout" and f"nothing came from the service for {WAIT:g} seconds" in late.value.detail
    assert time.monotonic() - started < WAIT + 3 * GAP + 1.0, "it stops at the silence, not at some later limit"
    assert len(service.requests) == 1, "the adapter asks once"


def test_an_answer_still_coming_at_the_steps_deadline_stops_there(serve):
    service = serve(chat_parts(WORDS))
    with pytest.raises(AiError) as late:
        ADAPTERS[CHAT](account(CHAT, service.url)).run(replace(TASK, deadline=time.monotonic() + 3 * GAP), "m")
    assert late.value.kind == "timeout" and "time allowance" in late.value.detail


def test_an_account_with_streaming_off_waits_for_the_whole_answer_up_to_the_deadline(serve):
    """A service that refuses streaming: the whole answer is one silence, so the deadline is its limit, not the wait."""
    whole = json.dumps({"model": "m", "choices": [{"message": {"content": "all of it"}, "finish_reason": "stop"}]})
    service = serve([], gap=2 * WAIT, whole=whole)
    task = replace(TASK, deadline=time.monotonic() + 10 * WAIT)
    result = ADAPTERS[CHAT](account(CHAT, service.url, stream=False)).run(task, "m")
    assert result.text == "all of it" and "stream" not in service.requests[0]


def test_an_error_sent_in_the_middle_of_an_answer_is_read_by_its_code(serve):
    parts = chat_parts(["a "])[:1] + [f"data: {json.dumps({'error': {'code': 429, 'message': 'slow down'}})}\n\n"]
    service = serve(parts, gap=0)
    with pytest.raises(AiError) as failed:
        ADAPTERS[CHAT](account(CHAT, service.url)).run(TASK, "m")
    assert failed.value.kind == "rate_limited"


def test_an_answer_cut_off_before_its_end_is_a_broken_exchange_never_a_short_answer(serve):
    service = serve(message_parts(WORDS)[:5], gap=0)
    with pytest.raises(AiError) as failed:
        ADAPTERS[MESSAGES](account(MESSAGES, service.url)).run(TASK, "m")
    assert failed.value.kind == "provider_down"


def test_a_preset_for_a_server_on_this_computer_carries_a_longer_wait():
    """A model on a laptop may load and read a long packet for minutes before its first word: the local presets start
    with a wait well past the default, which a hosted preset keeps."""
    default = ProviderSettings.model_fields["timeout_seconds"].default
    local = [e for e in known_endpoints() if e["local"] and e["adapter"] != "cli-agent"]
    assert len(local) >= 2, local
    for entry in local:
        made = ProviderSettings.model_validate({**entry["settings"], "adapter": entry["adapter"], "models": {"m": "m"}})
        assert made.timeout_seconds >= 300 > default, entry["id"]
        assert made.stream, entry["id"]
    hosted = next(e for e in known_endpoints() if not e["local"] and e["adapter"] == CHAT)
    assert (
        ProviderSettings.model_validate({**hosted["settings"], "adapter": hosted["adapter"]}).timeout_seconds == default
    )
