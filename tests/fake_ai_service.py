"""A small AI service on this computer, for tests that run the real evaluator against real HTTP calls: it answers every
request with the same words and says how many tokens it used. No network is reached and no real account is called."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

#: An answer that reads as a finished one with nothing to do.
NOTHING_TO_DO = json.dumps({"summary": "Nothing to do.", "ops": []})


class FakeAi:
    """Speaks the common chat-completions interface. `each` is called with the number of the request (from 1) before
    it is answered, so a test can act in the middle of a run; `status` makes every answer a refusal with that code."""

    def __init__(self, *, read: int = 1000, written: int = 100, answer: str = NOTHING_TO_DO) -> None:
        self.read, self.written, self.answer = read, written, answer
        self.requests: list[dict[str, Any]] = []
        self.each: Callable[[int], None] | None = None
        self.status = 200
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # the test's output stays quiet
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                service.requests.append(json.loads(self.rfile.read(length) or b"{}"))
                if service.each is not None:
                    service.each(len(service.requests))
                body = (
                    {
                        "model": "m-served",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": service.answer},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": service.read, "completion_tokens": service.written},
                    }
                    if service.status == 200
                    else {"error": {"message": "refused"}}
                )
                self._send(service.status, body)

            def do_GET(self) -> None:  # noqa: N802
                self._send(200, {"data": [{"id": "m-1"}, {"id": "m-2"}]})

            def _send(self, status: int, body: dict[str, Any]) -> None:
                sent = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(sent)))
                    self.end_headers()
                    self.wfile.write(sent)
                except (BrokenPipeError, ConnectionResetError):
                    return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> FakeAi:
        self._thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
