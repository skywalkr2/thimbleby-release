"""What an AI account's service says or leaves out never stops more of the person's work than it has to (design 6.16):
a model the key may not use, a long silence before the answer starts, a request field the service refuses, an answer
that breaks off, a limit that has lifted, and a long request that is still being answered. A small server on this
computer stands in for the service; no network is reached."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.ai.adapters import ADAPTERS
from engine.ai.learning_check import CHECK_REQUEST
from engine.ai.pauses import NO_RESET, Pauses, pauses_path, refused_hold
from engine.ai.router import AccountPaused, Router
from engine.ai.task import AiError
from engine.config.schema import Price, ProviderSettings
from engine.legacy_names import private_dir
from engine.today_queue import queue
from engine.worker import Events, Worker, release_account
from tests.conftest import connection_answer
from tests.test_silent_stops import ANSWER, account_of, data, env, hand  # noqa: F401  (the fixture and helpers)
from tests.test_slow_answers import CHAT, MESSAGES, TASK, WORDS, chat_parts, message_parts

REPO = Path(__file__).resolve().parents[1]
#: What the made-up account charges: known, and small enough that no run asks the person first.
PRICE = {"input_per_million": 0.01, "output_per_million": 0.01}
#: The account's wait in these tests, in seconds, and a silence well past it.
WAIT = 0.4
SILENT = 3 * WAIT


@dataclass
class Reply:
    """What the made-up service does with one request: wait `after` seconds, then send `whole` (a JSON body with
    `status`) or `parts` (events, each `gap` seconds after the last; a part that is a number is a silence)."""

    whole: dict | None = None
    status: int = 200
    parts: list = field(default_factory=list)
    after: float = 0.0
    gap: float = 0.0
    headers: dict = field(default_factory=dict)


class Service:
    """A service on this computer that answers each request with what `answer(body, number)` gives, and keeps the
    requests it took."""

    def __init__(self, answer: Callable[[dict, int], Reply]):
        self.requests: list[dict] = []
        self.done = threading.Event()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # the test's output stays quiet
                pass

            def _whole(self, status: int, body: dict, headers: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # the model list
                self._whole(200, {"data": [{"id": "small"}, {"id": "big"}]}, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                service.requests.append(body)
                reply = answer(body, len(service.requests))
                try:
                    service.done.wait(reply.after)
                    if reply.whole is not None:
                        if usage := reply.whole.get("usage"):  # a service counts all it was sent
                            text = json.dumps(body.get("messages") or body)
                            usage["prompt_tokens"] = max(usage.get("prompt_tokens") or 0, len(text) // 4)
                        self._whole(reply.status, reply.whole, reply.headers)
                        return
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.end_headers()
                    self.wfile.flush()
                    for part in reply.parts:
                        if isinstance(part, int | float):
                            service.done.wait(part)
                            continue
                        service.done.wait(reply.gap)
                        self.wfile.write(part.encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.done.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve() -> Iterator:
    made: list[Service] = []

    def start(answer: Callable[[dict, int], Reply]) -> Service:
        made.append(Service(answer))
        return made[-1]

    yield start
    for service in made:
        service.close()


def chat(text: str = ANSWER, finish: str = "stop", **choice) -> dict:
    """A whole chat-completions answer."""
    return {
        "model": "m-served",
        "choices": [{"index": 0, "message": {"content": text}, "finish_reason": finish, **choice}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }


def message(text: str = ANSWER) -> dict:
    """A whole answer of the messages interface."""
    return {
        "model": "m-served",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 11, "output_tokens": 7},
    }


def refusal(said: str, status: int = 400, **error) -> Reply:
    return Reply({"error": {"message": said, "type": "invalid_request_error", **error}}, status)


WHOLE = {CHAT: chat, MESSAGES: message}
PARTS = {CHAT: chat_parts, MESSAGES: message_parts}
BOTH = pytest.mark.parametrize("adapter", [CHAT, MESSAGES], ids=["chat", "messages"])


def settings_for(adapter: str, url: str, wait: float = WAIT, **more) -> ProviderSettings:
    """An account with a test's short wait: the schema's own floor is for people, so it is set past validation."""
    made = ProviderSettings.model_validate(
        {"adapter": adapter, "base_url": url, "models": {"default": "small", "harder": "big"}, **more}
    )
    return made.model_copy(update={"timeout_seconds": wait, "connect_seconds": 2})


def put_account(setup, url: str, name: str | None = None, adapter: str = CHAT, **more) -> str:
    """Make the made-up service an account of the test's workspace: the one its work runs on, unless named."""
    _, cfg, _, _ = setup
    name = name or account_of(cfg)
    allowed = {"allowed_data": ["open", "internal", "restricted"], "accepted_unchecked": True}
    cfg.ai.providers[name] = settings_for(adapter, url, **{**allowed, **more})
    cfg.ai.prices[f"{name}/default"] = Price(**PRICE)
    return name


def worker_for(setup) -> Worker:
    ws, cfg, store, clock = setup
    return Worker(
        ws,
        store,
        cfg,
        Events(),
        router_factory=lambda: Router(cfg, store, env={}, now=clock, sleep=lambda s: None),
        now=clock,
    )


def run_all(setup) -> None:
    worker = worker_for(setup)
    while worker.run_pending():
        pass


def paused_lines(setup) -> list:
    ws, cfg, store, clock = setup
    return [x for x in queue(ws, store, cfg, clock()) if x.kind == "paused"]


# ---- a model the key may not use (S-1862) -----------------------------------------------------------------------

NOT_THIS_MODEL = {
    "its code": {"message": "This project may not use what it asked for.", "code": "model_not_found"},
    "its parameter": {"message": "This key may not use what it asked for.", "param": "model"},
    "the model asked for": {"message": "The key is not allowed to use the model `big`."},
}


@BOTH
@pytest.mark.parametrize("error", NOT_THIS_MODEL.values(), ids=NOT_THIS_MODEL.keys())
def test_a_403_that_names_a_model_is_about_the_model_never_the_key(serve, adapter, error):
    service = serve(lambda body, n: Reply({"error": {"type": "permission_error", **error}}, 403))
    with pytest.raises(AiError) as refused:
        ADAPTERS[adapter](settings_for(adapter, service.url)).run(TASK, "big")
    assert refused.value.kind == "no_allowed_model"


@BOTH
@pytest.mark.parametrize(
    ("status", "said"),
    [(401, "The key can't use the model `big`."), (403, "This key was turned off."), (403, "A bigger plan is needed.")],
)
def test_a_401_and_a_403_that_names_no_model_are_still_a_refused_key(serve, adapter, status, said):
    service = serve(lambda body, n: Reply({"error": {"message": said, "type": "permission_error"}}, status))
    with pytest.raises(AiError) as refused:
        ADAPTERS[adapter](settings_for(adapter, service.url)).run(TASK, "big")
    assert refused.value.kind == "auth"


def test_everyday_work_goes_on_when_the_key_may_not_use_the_stronger_model(env, serve):  # noqa: F811
    _, cfg, store, clock = env
    denied = NOT_THIS_MODEL["the model asked for"]
    service = serve(lambda body, n: Reply({"error": denied}, 403) if body["model"] == "big" else Reply(chat()))
    account = put_account(env, service.url)
    router = Router(cfg, store, env={}, now=clock, sleep=lambda s: None)
    with pytest.raises(AiError) as refused:
        router.call(TASK, request_id="REQ-1", use=f"{account}/harder")
    assert refused.value.kind == "no_allowed_model"
    assert refused_hold(private_dir(store.path.parent), account) is None
    everyday = [hand(env, f"Note {n}: the printer ships the proofs on the fifth.") for n in range(3)]
    run_all(env)
    assert [data(env, r)["state"] for r in everyday] == ["review"] * 3
    assert paused_lines(env) == []


def test_the_stop_says_the_account_may_not_use_the_model_without_naming_it():
    from engine.ai.smoke import _problem
    from engine.dispatcher import _ai_failure

    err = AiError("no_allowed_model", 'HTTP 403: {"error": {"message": "no access to model `big-one`"}}')
    for said in (_ai_failure(err), _problem(err, "hosted")):
        assert "doesn't let this account use this model" in said and "big-one" not in said


# ---- silent before the answer starts (S-1863) --------------------------------------------------------------------


@BOTH
def test_an_account_silent_past_its_wait_before_its_first_part_still_answers(serve, adapter):
    service = serve(lambda body, n: Reply(parts=PARTS[adapter](WORDS), after=SILENT))
    task = replace(TASK, deadline=time.monotonic() + 20 * WAIT)
    assert ADAPTERS[adapter](settings_for(adapter, service.url)).run(task, "small").text == "".join(WORDS)
    assert len(service.requests) == 1


@BOTH
def test_a_stream_opened_at_once_and_then_silent_while_the_model_thinks_still_answers(serve, adapter):
    """The opening events say nothing of the answer yet: the wait between parts starts with its first words."""
    opening = {
        CHAT: ['data: {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}\n\n', ": hello\n\n"],
        MESSAGES: message_parts(WORDS)[:2],
    }[adapter]
    rest = message_parts(WORDS)[3:] if adapter == MESSAGES else chat_parts(WORDS)
    service = serve(lambda body, n: Reply(parts=[*opening, SILENT, *rest]))
    task = replace(TASK, deadline=time.monotonic() + 20 * WAIT)
    assert ADAPTERS[adapter](settings_for(adapter, service.url)).run(task, "small").text == "".join(WORDS)


@BOTH
def test_a_whole_answer_from_a_service_that_ignores_streaming_is_waited_for_up_to_the_deadline(serve, adapter):
    service = serve(lambda body, n: Reply(WHOLE[adapter]("all of it"), after=SILENT))
    task = replace(TASK, deadline=time.monotonic() + 20 * WAIT)
    assert ADAPTERS[adapter](settings_for(adapter, service.url)).run(task, "small").text == "all of it"
    assert service.requests[0]["stream"] is True


@BOTH
def test_a_silence_after_the_answer_has_started_still_stops_at_the_accounts_wait(serve, adapter):
    parts = PARTS[adapter](WORDS)
    service = serve(lambda body, n: Reply(parts=[*parts[:6], 30, *parts[6:]]))
    began = time.monotonic()
    with pytest.raises(AiError) as late:
        ADAPTERS[adapter](settings_for(adapter, service.url)).run(replace(TASK, deadline=began + 60), "small")
    assert late.value.kind == "timeout" and f"for {WAIT:g} seconds" in late.value.detail
    assert time.monotonic() - began < 10, "it stops at the wait, far from the deadline"


@BOTH
def test_an_account_that_never_starts_its_answer_stops_at_the_deadline_saying_how_long_it_was(serve, adapter):
    service = serve(lambda body, n: Reply(WHOLE[adapter](), after=30))
    began = time.monotonic()
    with pytest.raises(AiError) as late:
        ADAPTERS[adapter](settings_for(adapter, service.url)).run(replace(TASK, deadline=began + 1.5), "small")
    assert late.value.kind == "timeout" and "nothing came from the service for 1.5 seconds" in late.value.detail
    assert 1.4 < time.monotonic() - began < 10


def test_a_silent_account_leaves_the_backup_its_turn_within_the_steps_allowance(env, serve):  # noqa: F811
    _, cfg, store, clock = env
    silent = serve(lambda body, n: Reply(chat(), after=60))
    backup = serve(lambda body, n: Reply(chat("from the backup")))
    put_account(env, silent.url)
    put_account(env, backup.url, "second")
    cfg.ai.tiers["routine"].fallback = ["second/default"]
    cfg.steward.ai_step_deadline_minutes = 4 / 60
    began = time.monotonic()
    result, choice, _ = Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-1")
    assert (choice.provider, result.text) == ("second", "from the backup")
    assert 1.5 < time.monotonic() - began < 4, "the silent account had its share of the allowance, not all of it"


def test_an_account_given_a_longer_wait_than_the_steps_allowance_has_it(env, serve):  # noqa: F811
    """What the slow stop tells the person to do works: a longer wait on the account lets its slow answer finish."""
    _, cfg, store, clock = env
    service = serve(lambda body, n: Reply(chat("at last"), after=1.5))
    account = put_account(env, service.url)
    cfg.steward.ai_step_deadline_minutes = 0.5 / 60
    router = Router(cfg, store, env={}, now=clock)
    with pytest.raises(AiError) as late:
        router.call(TASK, request_id="REQ-1")
    assert late.value.kind == "timeout"
    cfg.ai.providers[account].timeout_seconds = 20
    assert router.call(TASK, request_id="REQ-2")[0].text == "at last"


# ---- a limit that has lifted lets its waiting work go (S-1864) ----------------------------------------------------

LIMITS = {"out of credit": (402, {}), "a rate limit": (429, {"retry-after": "7200"})}


def said(body: dict) -> str:
    """What a working account answers: the check's own small calls as the check expects, and any work with a note."""
    asked = body["messages"][-1]["content"]
    if asked == CHECK_REQUEST or '{"ok": true}' in asked:
        return connection_answer(SimpleNamespace(request=asked))
    return ANSWER


@pytest.fixture
def limited(env, serve, monkeypatch):  # noqa: F811
    """A workspace whose account says it is at a limit until the test lets it answer, with three notes waiting on it."""
    import yaml

    ws, _, store, _ = env

    def start(status: int, headers: dict) -> SimpleNamespace:
        open_ = threading.Event()
        body = {"error": {"message": "limit reached"}}
        service = serve(lambda b, n: Reply(chat(said(b))) if open_.is_set() else Reply(body, status, headers=headers))
        account = account_of(env[1])
        path = ws.config_dir / "ai.yaml"
        kept = yaml.safe_load(path.read_text(encoding="utf-8"))
        kept["providers"][account] = {
            "adapter": CHAT,
            "base_url": service.url,
            "models": {"default": "small"},
            "allowed_data": ["open", "internal", "restricted"],
        }
        kept.setdefault("prices", {})[f"{account}/default"] = PRICE
        path.write_text(yaml.safe_dump(kept, sort_keys=False), encoding="utf-8")
        setup = (ws, ws.config(env={}), store, env[3])
        waiting = [hand(setup, f"Note {n}: the cover files are late.") for n in range(3)]
        run_all(setup)
        assert [data(setup, r)["cause"]["kind"] for r in waiting] == ["paused"] * 3
        return SimpleNamespace(setup=setup, account=account, waiting=waiting, service=service, open=open_)

    return start


@pytest.mark.parametrize(("status", "headers"), LIMITS.values(), ids=LIMITS.keys())
def test_a_passing_test_lets_the_work_waiting_on_a_limit_go(limited, status, headers):
    made = limited(status, headers)
    ws, cfg, store, _ = made.setup
    [line] = paused_lines(made.setup)
    assert line.count == 3
    client = TestClient(
        create_app(ws, cfg, "t", store=store, start_worker=False), headers={"Authorization": "Bearer t"}
    )
    press = f"{cfg.server.base_path.rstrip('/')}/api/ai/accounts/{made.account}/test"
    assert client.post(press).json()[0]["ok"] is False
    assert paused_lines(made.setup)[0].count == 3, "a Test the service still refuses changes nothing"
    made.open.set()
    assert client.post(press).json()[0]["ok"] is True
    run_all(made.setup)
    assert [data(made.setup, r)["state"] for r in made.waiting] == ["review"] * 3
    assert paused_lines(made.setup) == []


def test_the_command_that_checks_the_accounts_lets_the_waiting_work_go_too(limited, capsys):
    from engine.cli import main

    made = limited(*LIMITS["out of credit"])
    made.open.set()
    main(["ai", "test", "-w", str(made.setup[0].root)])
    capsys.readouterr()
    run_all(made.setup)
    assert [data(made.setup, r)["state"] for r in made.waiting] == ["review"] * 3


def test_the_today_line_stays_while_work_still_waits_on_a_limit_that_was_lifted(limited):
    made = limited(*LIMITS["out of credit"])
    _, _, store, clock = made.setup
    Pauses(pauses_path(store), clock).clear(made.account)
    [line] = paused_lines(made.setup)
    assert (line.account, line.count) == (made.account, 3) and line.waiting
    assert release_account(store, {made.account}) == 3
    assert paused_lines(made.setup) == []


def test_an_answer_that_shows_a_limit_has_lifted_lets_the_waiting_work_go(limited):
    """Two calls at once: one is told the account is at its limit while the other is still being answered."""
    made = limited(*LIMITS["out of credit"])
    _, cfg, store, clock = made.setup
    pauses = Pauses(pauses_path(store), clock)
    pauses.clear(made.account)

    class Answers:
        def run(self, task, model):
            from engine.ai.task import AiResult

            pauses.pause(made.account, NO_RESET)
            return AiResult(text=ANSWER, model_served="m", seconds=0.0)

    Router(cfg, store, env={}, now=clock, adapter_factory=lambda *a: Answers()).call(TASK, request_id="REQ-9")
    assert [data(made.setup, r)["cause"] for r in made.waiting] == [None] * 3


# ---- a request field the service refuses (S-1865) -----------------------------------------------------------------


def refuses(*fields: str, status: int = 400, model: str | None = None) -> Callable[[dict, int], Reply]:
    """A service that answers `status` to any request carrying one of these fields, and answers the rest."""

    def answer(body: dict, n: int) -> Reply:
        found = next((f for f in fields if f in body and model in (None, body["model"])), None)
        if found:
            return refusal(f"Unrecognized request argument supplied: {found}", status)
        if body.get("stream"):
            return Reply(parts=PARTS[CHAT if "max_tokens" in body and "system" not in body else MESSAGES]([ANSWER]))
        return Reply(message() if "system" in body else chat())

    return answer


@pytest.mark.parametrize("status", [400, 422])
def test_a_service_that_refuses_the_counts_field_is_asked_once_more_without_it_and_it_stays_off(env, serve, status):  # noqa: F811
    _, cfg, store, clock = env
    service = serve(refuses("stream_options", status=status))
    put_account(env, service.url)
    first = Router(cfg, store, env={}, now=clock)
    assert first.call(TASK, request_id="REQ-1")[0].text == ANSWER
    assert [("stream" in b, "stream_options" in b) for b in service.requests] == [(True, True), (True, False)]
    # A new process reads what was kept: no later request carries the field, so none is sent twice.
    for n in range(3):
        Router(cfg, store, env={}, now=clock).call(TASK, request_id=f"REQ-{n + 2}")
    assert len(service.requests) == 5 and all("stream_options" not in b for b in service.requests[1:])


@BOTH
def test_a_service_that_refuses_streaming_is_asked_for_the_whole_answer_and_stays_so(env, serve, adapter):  # noqa: F811
    _, cfg, store, clock = env
    service = serve(refuses("stream"))
    put_account(env, service.url, adapter=adapter)
    assert Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-1")[0].text == ANSWER
    sent = len(service.requests)
    assert sent == (3 if adapter == CHAT else 2) and "stream" not in service.requests[-1]
    assert Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-2")[0].text == ANSWER
    assert len(service.requests) == sent + 1 and "stream" not in service.requests[-1]


def test_the_account_check_passes_on_a_service_that_refuses_the_field_and_the_work_after_it_sends_once(env, serve):  # noqa: F811
    from engine.ai.smoke import account_test

    _, cfg, store, clock = env
    service = serve(lambda b, n: refusal("no such field") if "stream_options" in b else Reply(chat('{"ok": true}')))
    account = put_account(env, service.url)
    [call] = [r for r in account_test(cfg, {}, account, store=store) if r.part == "call"]
    assert call.ok and call.detail == "answered"
    before = len(service.requests)
    Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-1")
    assert len(service.requests) == before + 1


def test_a_400_for_another_reason_is_not_asked_again_once_the_account_has_answered(env, serve):  # noqa: F811
    """A refusal of the request itself costs no extra requests: the fields it carries were taken before."""
    _, cfg, store, clock = env
    service = serve(lambda body, n: refusal("this is too long to read") if n > 1 else Reply(chat()))
    put_account(env, service.url)
    router = Router(cfg, store, env={}, now=clock)
    router.call(TASK, request_id="REQ-1")
    with pytest.raises(AiError) as failed:
        router.call(TASK, request_id="REQ-2")
    assert failed.value.kind == "other" and "too long" in failed.value.detail
    assert len(service.requests) == 2


def test_a_service_that_refuses_every_request_is_asked_without_the_fields_once_not_every_time(env, serve):  # noqa: F811
    _, cfg, store, clock = env
    service = serve(lambda body, n: refusal("something else is wrong"))
    put_account(env, service.url)
    counts = []
    for n in range(3):
        with pytest.raises(AiError):
            Router(cfg, store, env={}, now=clock).call(TASK, request_id=f"REQ-{n}")
        counts.append(len(service.requests))
    assert counts == [3, 4, 5]


def test_a_refusal_with_its_own_meaning_is_never_asked_again(env, serve):  # noqa: F811
    _, cfg, store, clock = env
    service = serve(lambda body, n: refusal("Your credit balance is too low"))
    put_account(env, service.url)
    with pytest.raises(AccountPaused):
        Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-1")
    assert len(service.requests) == 1


def test_an_account_moved_to_another_address_is_asked_as_it_is_set_up_again(env, serve):  # noqa: F811
    _, cfg, store, clock = env
    account = put_account(env, serve(refuses("stream_options")).url)
    Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-1")
    other = serve(refuses())
    cfg.ai.providers[account].base_url = other.url
    Router(cfg, store, env={}, now=clock).call(TASK, request_id="REQ-2")
    assert "stream_options" in other.requests[0]


# ---- the wait the person can set (S-1866) ------------------------------------------------------------------------


def test_the_person_sets_an_accounts_wait_and_its_check_still_counts(tmp_path):
    """The wait is a field of the account's form, and a backup given longer goes on standing in: it was checked."""
    from engine.ai.adapters.stub import set_responder
    from engine.ai.checked import check_outdated, is_checked, remember
    from engine.ai.smoke import account_test
    from engine.config import load_config
    from tests.test_setup import client, make

    ws, cfg, store = make(tmp_path)
    tier = next(t for t, s in cfg.ai.tiers.items() if s.use)
    ref = cfg.ai.tiers[tier].use
    name = ref.partition("/")[0]
    set_responder(connection_answer)
    remember(ws, cfg, account_test(cfg, {}, name, tier=tier, store=store))
    assert is_checked(ws, cfg, ref, tier)
    c, api = client(ws, cfg, store)

    def row() -> dict:
        return next(a for a in c.get(f"{api}/ai/accounts").json() if a["name"] == name)

    def change(seconds: int):
        stamp = c.get(f"{api}/settings").json()["fingerprint"]
        return c.post(f"{api}/ai/accounts/{name}", json={"fingerprint": stamp, "wait_seconds": seconds})

    assert row()["wait_seconds"] == cfg.ai.providers[name].timeout_seconds
    assert change(1).status_code == 422 and change(3601).status_code == 422
    changed = change(900)
    assert changed.status_code == 200, changed.text
    assert row()["wait_seconds"] == 900
    now = load_config(ws.config_dir, env={})
    assert now.ai.providers[name].timeout_seconds == 900
    assert is_checked(ws, now, ref, tier) and not check_outdated(ws, now, ref)
    now.ai.providers[name].base_url = "http://127.0.0.1:9/v1"
    assert not is_checked(ws, now, ref, tier), "any other change of the account still asks for a new check"


def test_the_slow_stop_names_only_what_the_person_can_do():
    from engine.dispatcher import too_slow

    words = json.loads((REPO / "web/src/wording/en.json").read_text(encoding="utf-8"))
    choice = words["ai_accounts.wait_set"]
    waited = too_slow(None, AiError("timeout", "nothing came from the service for 90 seconds"))
    assert f'choose "{choice}"' in waited and "for 90 seconds" in waited
    refused = too_slow(None, AiError("timeout", "the service didn't take the connection", longer_helps=False))
    assert choice not in refused and "another account" in refused


# ---- a long request that is still being answered isn't stuck (S-1867) ----------------------------------------------


@pytest.mark.parametrize("kind", ["parts keep arriving", "silent before it starts"])
def test_a_long_request_that_is_still_being_answered_is_not_shown_as_stuck(env, serve, kind):  # noqa: F811
    _, cfg, _, _ = env
    slow = {
        "parts keep arriving": Reply(parts=chat_parts([ANSWER, *[" "] * 11]), gap=0.3),
        "silent before it starts": Reply(chat(), after=4),
    }[kind]
    service = serve(lambda body, n: slow)
    put_account(env, service.url)
    cfg.steward.background_stuck_after_minutes = 1.5 / 60  # a loop is stuck after a second and a half here
    hand(env)
    worker = worker_for(env)
    worker.packet_pool = lambda: None
    loop = threading.Thread(target=worker.run_pending, daemon=True)
    worker._beats["requests"] = worker.awake()
    worker._loop_threads["requests"] = loop
    loop.start()
    seen, began, asked = set(), time.monotonic(), None
    while loop.is_alive() and time.monotonic() - began < 60:
        if service.requests:
            asked = asked or time.monotonic()
            if time.monotonic() - asked < 3:  # only while the service is still answering, not the work before or after
                seen.add(worker.loop_health()["requests"])
        loop.join(0.05)
    assert asked and time.monotonic() - asked > 3, "the answer took longer than the limit, so the test proves it"
    assert seen == {"ok"}


def test_a_call_that_hangs_past_its_own_limit_is_still_shown_as_stuck(env):  # noqa: F811
    """The loop checks in only while the call is within the time it was given: one that never ends goes quiet."""
    _, cfg, store, clock = env
    put_account(env, "http://127.0.0.1:9")
    cfg.steward.background_stuck_after_minutes = 0.4 / 60
    cfg.steward.ai_step_deadline_minutes = 0.6 / 60
    let_go, beats = threading.Event(), []

    class Hangs:
        def run(self, task, model):
            let_go.wait(20)
            raise AiError("provider_down", "gone")

    router = Router(cfg, store, env={}, now=clock, adapter_factory=lambda *a: Hangs())
    router.check_in = lambda: beats.append(time.monotonic())

    def call() -> None:
        with pytest.raises(AiError):
            router.call(TASK, request_id="REQ-1")

    running = threading.Thread(target=call, daemon=True)
    began = time.monotonic()
    running.start()
    running.join(1.6)
    quiet_since = max(beats)
    assert running.is_alive() and len(beats) > 3 and quiet_since - began < 1.0
    let_go.set()
    running.join(5)


# ---- an answer that broke off (S-1868) ------------------------------------------------------------------------------

HALF = "The first half of the answer, and then"
BROKEN = {
    "a whole answer that finished with an error": Reply(chat(HALF, finish="error")),
    "an error inside a whole answer's choice": Reply(chat(HALF, error={"code": 502, "message": "upstream broke"})),
    "a stream that finished with an error": Reply(
        parts=[
            f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'content': HALF}}]})}\n\n",
            f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'error'}]})}\n\n",
            "data: [DONE]\n\n",
        ]
    ),
    "an error inside a streamed choice": Reply(
        parts=[
            f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'content': HALF}}]})}\n\n",
            f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'error': {'message': 'upstream broke'}}]})}\n\n",
            f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n",
            "data: [DONE]\n\n",
        ]
    ),
}


@pytest.mark.parametrize("reply", BROKEN.values(), ids=BROKEN.keys())
def test_an_answer_that_ends_with_an_error_is_the_service_down_never_a_whole_answer(serve, reply):
    service = serve(lambda body, n: reply)
    with pytest.raises(AiError) as failed:
        ADAPTERS[CHAT](settings_for(CHAT, service.url)).run(TASK, "small")
    assert failed.value.kind == "provider_down"


def test_an_empty_error_beside_a_finished_answer_changes_nothing(serve):
    """Some services send the field with nothing in it on every answer."""
    service = serve(lambda body, n: Reply(chat("all of it", error=None)))
    assert ADAPTERS[CHAT](settings_for(CHAT, service.url)).run(TASK, "small").text == "all of it"


def test_a_messages_answer_that_stopped_on_an_error_is_the_service_down(serve):
    service = serve(lambda body, n: Reply({**message(HALF), "stop_reason": "error"}))
    with pytest.raises(AiError) as failed:
        ADAPTERS[MESSAGES](settings_for(MESSAGES, service.url)).run(TASK, "small")
    assert failed.value.kind == "provider_down"
