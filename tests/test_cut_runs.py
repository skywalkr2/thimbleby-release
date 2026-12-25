"""A model on the person's own computer that holds less than one read takes (design 6.16, "A packet that fits the
model's window"). A small server on this computer stands in for the program: it keeps only the last part of a request
that is too long and answers it, says nothing, and counts only what it kept. The check says so before any work, a cut
run is never an answer, its work waits, and the account's own count never moves for it."""

from __future__ import annotations

import json
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from engine.ai import calibration, read_size
from engine.ai.adapters import ADAPTERS, GENERIC_ADAPTER
from engine.ai.checked import folder_of, remember
from engine.ai.key_check import check_account
from engine.ai.learning_check import CHECK_REQUEST
from engine.ai.pauses import TOO_LONG, Pauses, pauses_path, refused_hold
from engine.ai.router import AccountPaused, Router
from engine.ai.smoke import account_test, lift_pauses
from engine.ai.task import AiError, AiResult, AiTask
from engine.config.schema import Price, ProviderSettings
from engine.legacy_names import private_dir
from engine.storage import WriteContext
from engine.today_queue import queue
from engine.worker import Events, Worker, release_account
from tests.conftest import connection_answer
from tests.test_silent_stops import ANSWER, account_of, data, env, hand  # noqa: F401  (the fixture and helpers)

MODEL = "small-model"
CHARS_PER_TOKEN = 4.4
#: The pages where a local program says the size its models run with: the loaded models, or the loaded copies of each.
LOADED, COPIES = "/api/ps", "/api/v1/models"


class LocalServer:
    """A program that runs a model holding `holds` tokens. A longer request is cut to its last half and answered with
    no word of it. `count(real, sent)` is what it reports having read (None: nothing); `says` is the page of its own
    where it names the size it runs with, if any."""

    def __init__(self, holds: int):
        self.holds, self.says = holds, None
        self.count = lambda kept, sent: {"prompt_tokens": kept, "completion_tokens": 9}
        self.answer = ANSWER
        self.refuses, self.slow = False, 0.0
        self.over = threading.Event()
        self.sent: list[str] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/v1/models":
                    self._reply(200, {"data": [{"id": MODEL}]})
                elif self.path == server.says == LOADED:
                    self._reply(200, {"models": [{"name": MODEL, "model": MODEL, "context_length": server.holds}]})
                elif self.path == server.says == COPIES:
                    loaded = [{"id": MODEL, "config": {"context_length": server.holds}}]
                    model = {"key": MODEL, "loaded_instances": loaded, "max_context_length": 262144}
                    self._reply(200, {"models": [model]})
                else:
                    self._reply(404, {"error": "no such page"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                text = "".join(m["content"] for m in body["messages"])
                server.sent.append(text)
                if len(text) > 50_000 and server.over.wait(server.slow):
                    return
                sent = kept = round(len(text) / CHARS_PER_TOKEN)
                if sent > server.holds:
                    if server.refuses:
                        said = f"request ({sent} tokens) exceeds the available context size ({server.holds} tokens)"
                        self._reply(400, {"error": {"message": said, "type": "exceed_context_size_error"}})
                        return
                    kept = server.holds // 2
                    text = text[-round(kept * CHARS_PER_TOKEN) :]
                choice = {"index": 0, "message": {"content": server.says_back(text)}, "finish_reason": "stop"}
                usage = server.count(kept, sent)
                self._reply(200, {"model": MODEL, "choices": [choice], **({"usage": usage} if usage else {})})

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def says_back(self, text: str) -> str:
        """The answer a model gives to what it was left with."""
        if "Which word were you told" in text:
            found = text.partition("The word to remember is ")[2].partition(".")[0]
            return json.dumps({"word": found or "none"})
        if CHECK_REQUEST in text or '{"ok": true}' in text:
            asked = CHECK_REQUEST if CHECK_REQUEST in text else ""
            return connection_answer(AiTask("t", "", "", asked, {}))
        return self.answer

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}/v1"

    @property
    def long_requests(self) -> int:
        return sum(1 for text in self.sent if len(text) > 50_000)


@pytest.fixture
def server():
    made = LocalServer(4096)
    yield made
    made.over.set()
    made.http.shutdown()
    made.http.server_close()


def settings_of(server: LocalServer, **more) -> ProviderSettings:
    return ProviderSettings(
        **{"adapter": GENERIC_ADAPTER, "base_url": server.url, "models": {"everyday": MODEL}, **more}
    )


def on_server(env, server: LocalServer, **more):  # noqa: F811
    """The workspace with its everyday account on the local server, and nothing else to turn to."""
    ws, cfg, store, clock = env
    account = account_of(cfg)
    more.setdefault("kind", "local")  # as the setup saves one
    more.setdefault("allowed_data", ["open", "internal", "restricted"])
    ai = cfg.ai.model_copy(deep=True)
    ai.providers[account] = settings_of(server, **more)
    for tier in ai.tiers.values():
        tier.use, tier.fallback = f"{account}/everyday", []
    return (ws, replace(cfg, files={**cfg.files, "ai": ai}), store, clock), account


def worker_on(env) -> Worker:  # noqa: F811
    ws, cfg, store, clock = env
    make = lambda: Router(cfg, store, env={}, now=clock, sleep=lambda s: None)  # noqa: E731
    return Worker(ws, store, cfg, Events(), router_factory=make, now=clock)


def press_test(env, account: str):  # noqa: F811
    """A press of Test, as the screen makes it: the results kept, the account held or let go by what they showed."""
    ws, cfg, store, _ = env
    results = account_test(cfg, {}, account, store=store)
    remember(ws, cfg, results)
    freed = lift_pauses(ws, results)
    if freed:
        release_account(store, freed)
    return results


def ratio(env, account: str) -> float:  # noqa: F811
    return calibration.lookup(folder_of(env[2]), account, MODEL).ratio


def a_read(env) -> AiTask:  # noqa: F811
    return read_size.ordinary(env[2], env[1]).task


# ---- what a read needs, in one place -------------------------------------------------------------------------------


def test_what_a_read_needs_comes_from_the_packet_the_app_builds_and_grows_with_the_reads_it_made(env):  # noqa: F811
    _, cfg, store, _ = env
    usual = read_size.ordinary(store, cfg)
    assert usual.sent == calibration.estimate_tokens(usual.task.size)
    assert usual.on() == usual.sent + usual.task.max_output
    longer = usual.task.size + 40_000
    with store.transaction() as tx:
        run = {"task": "notes", "outcome": "ok", "output_tokens": 5, "input_chars": longer, "provider": "x"}
        run |= {"model": MODEL, "tier": "routine", "started_at": env[3]().isoformat()}
        tx.create("run", run, WriteContext("engine", "trusted", "test"))
    assert read_size.ordinary(store, cfg).sent == calibration.estimate_tokens(longer)


# ---- said at setup and at the check, before any work ---------------------------------------------------------------


@pytest.mark.parametrize("page", [LOADED, COPIES])
def test_setup_and_the_check_say_the_size_the_program_gives_the_size_a_read_needs_and_where_to_change_it(
    env,  # noqa: F811
    server,
    page,
):
    server.says = page
    env, account = on_server(env, server)
    ws, cfg, store, _ = env
    needs = read_size.shown(read_size.ordinary(store, cfg).on())
    found = check_account(cfg, {}, settings_of(server), None, store=store)
    assert not found.ok and found.reason == "failed"
    failed = next(r for r in press_test(env, account) if not r.ok)
    for said in (found.message, failed.detail):
        assert "4,096" in said and needs in said and "context length" in said
        assert MODEL not in said
    assert server.long_requests == 0  # the size settled it: no long request was sent
    assert refused_hold(private_dir(ws.root), account)["kind"] == TOO_LONG


def test_a_server_that_says_nothing_of_its_size_is_found_out_with_one_long_request(env, server):  # noqa: F811
    env, account = on_server(env, server)
    _, cfg, store, _ = env
    found = check_account(cfg, {}, settings_of(server), None, store=store)
    assert not found.ok and "only part" in found.message
    assert read_size.shown(read_size.ordinary(store, cfg).on()) in found.message
    assert server.long_requests == 1
    longest = max(server.sent, key=len)
    assert len(longest) >= read_size.ordinary(store, cfg).sent * 4
    assert "marigold" in longest[:200] and "marigold" not in longest[200:]


def test_a_server_that_counts_nothing_is_found_out_by_the_word_it_cant_give_back(env, server):  # noqa: F811
    server.count = lambda kept, sent: None
    env, account = on_server(env, server)
    failed = next(r for r in press_test(env, account) if not r.ok)
    assert failed.part == "context" and "couldn't give back a word" in failed.detail


def test_a_model_that_holds_a_read_passes_and_the_long_request_corrects_the_estimates(env, server):  # noqa: F811
    server.holds = 60_000
    env, account = on_server(env, server)
    assert all(r.ok for r in press_test(env, account))
    assert server.long_requests == 1
    assert ratio(env, account) == pytest.approx(4 / CHARS_PER_TOKEN, rel=0.02)


def test_a_size_too_near_to_tell_by_the_apps_own_count_is_settled_by_the_services_count(env, server):  # noqa: F811
    env, account = on_server(env, server)
    usual = read_size.ordinary(env[2], env[1])
    server.says = LOADED
    server.holds = usual.on() - 500  # too small by the app's own count, enough by the model's
    assert all(r.ok for r in press_test(env, account))
    result, _, _ = Router(env[1], env[2], env={}, now=env[3]).call(a_read(env), request_id=None)
    assert result.text == ANSWER  # and a read goes through on what the check counted


def test_a_model_too_slow_to_tell_in_time_is_not_called_too_small(env, server):  # noqa: F811
    server.holds, server.slow = 60_000, 5.0
    env, account = on_server(env, server)
    ws, cfg, store, clock = env
    ui = cfg.ui.model_copy(update={"long_request_timeout_seconds": 1})
    results = press_test((ws, replace(cfg, files={**cfg.files, "ui": ui}), store, clock), account)
    assert all(r.ok for r in results) and "in time" in next(r for r in results if r.part == "context").detail


def test_the_long_request_is_never_sent_to_an_account_that_charges(env, server):  # noqa: F811
    env, account = on_server(env, server)
    ws, cfg, store, clock = env
    ai = cfg.ai.model_copy(deep=True)
    ai.prices = {f"{account}/everyday": Price(input_per_million=1.0, output_per_million=1.0)}
    press_test((ws, replace(cfg, files={**cfg.files, "ai": ai}), store, clock), account)
    assert server.sent and server.long_requests == 0


# ---- a cut run is never an answer ----------------------------------------------------------------------------------


def test_a_cut_run_is_no_answer_and_its_work_waits_until_the_model_holds_enough(env, server):  # noqa: F811
    env, account = on_server(env, server)
    ws, cfg, store, clock = env
    worker = worker_on(env)
    request = hand(env)
    worker.run_pending()
    left = data(env, request)
    assert (left["state"], (left["cause"] or {}).get("kind")) == ("queued", "paused")
    runs = [r.data for r in store.read().list("run") if r.data["task"] == "notes"]
    assert [(r["outcome"], r["error_kind"]) for r in runs] == [("error", TOO_LONG)]
    assert ratio(env, account) == 1.0  # what it counted never moved the account's count

    lines = [x for x in queue(ws, store, cfg, now=clock()) if x.kind == "paused"]
    assert [(x.account, x.hold_cause) for x in lines] == [(account, TOO_LONG)]

    calls = len(server.sent)
    worker.run_pending()
    assert len(server.sent) == calls  # nothing is sent again while it waits
    press_test(env, account)
    assert Pauses(pauses_path(store)).until(account) is not None  # still too small: its small calls don't free it

    server.holds = 60_000
    press_test(env, account)
    assert refused_hold(private_dir(ws.root), account) is None
    worker.run_pending()
    assert data(env, request)["state"] not in ("queued", "failed")


def test_a_size_known_to_be_too_small_holds_the_work_before_anything_is_sent(env, server):  # noqa: F811
    server.says = LOADED
    env, account = on_server(env, server)
    worker = worker_on(env)
    request = hand(env)
    worker.run_pending()
    left = data(env, request)
    assert (left["state"], (left["cause"] or {}).get("kind")) == ("queued", "paused"), left["waiting"]
    lines = [x for x in queue(env[0], env[2], env[1], now=env[3]()) if x.kind == "paused"]
    assert [(x.account, x.hold_cause) for x in lines] == [(account, TOO_LONG)]
    router = Router(env[1], env[2], env={}, now=env[3])
    with pytest.raises(AccountPaused) as stopped:
        router.call(a_read(env), request_id=None)
    assert "context length to" in str(stopped.value) and server.sent == []


def test_a_server_that_refuses_a_long_request_in_words_makes_the_work_wait_the_same_way(env, server):  # noqa: F811
    server.refuses = True
    env, account = on_server(env, server)
    task = a_read(env)
    task = replace(task, request=task.request + "word " * (task.size // 50))  # a read is seldom just the usual length
    with pytest.raises(AccountPaused):
        Router(env[1], env[2], env={}, now=env[3]).call(task, request_id=None)
    assert refused_hold(private_dir(env[0].root), account)["kind"] == TOO_LONG


def test_one_request_longer_than_a_read_stops_alone_with_what_to_do(env, server):  # noqa: F811
    server.holds = 60_000
    env, account = on_server(env, server)
    task = a_read(env)
    task = replace(task, request=task.request + "word " * 40_000)
    with pytest.raises(AiError) as stopped:
        Router(env[1], env[2], env={}, now=env[3]).call(task, request_id=None)
    assert stopped.value.kind == TOO_LONG and "context length to" in stopped.value.hint
    assert refused_hold(private_dir(env[0].root), account) is None
    from engine.dispatcher import _ai_failure

    assert "can't hold all" in _ai_failure(stopped.value) and "context length to" in _ai_failure(stopped.value)


def test_the_length_a_person_is_told_to_set_has_room_for_a_read_that_grew(env, server):  # noqa: F811
    server.says = LOADED
    env, account = on_server(env, server)
    said = next(r.detail for r in press_test(env, account) if not r.ok)
    server.holds = int(said.partition("context length to ")[2].partition(" ")[0].replace(",", ""))
    assert all(r.ok for r in press_test(env, account))
    task = a_read(env)
    task = replace(task, request=task.request + "word " * (task.size // 50))
    result, _, _ = Router(env[1], env[2], env={}, now=env[3]).call(task, request_id=None)
    assert result.text == ANSWER


@pytest.mark.parametrize(
    "count",
    [
        lambda kept, sent: {"prompt_tokens": round(sent * 0.75), "completion_tokens": 9},
        lambda kept, sent: {
            "prompt_tokens": 900,
            "prompt_tokens_details": {"cached_tokens": sent - 900},
            "completion_tokens": 9,
        },
        lambda kept, sent: None,
        lambda kept, sent: {"prompt_tokens": 0, "completion_tokens": 9},
    ],
    ids=["counts loosely", "counts cached apart", "reports nothing", "reports zero"],
)
def test_a_service_that_only_counts_differently_was_not_cut(env, server, count):  # noqa: F811
    server.holds, server.count = 60_000, count
    env, _ = on_server(env, server)
    result, _, _ = Router(env[1], env[2], env={}, now=env[3]).call(a_read(env), request_id=None)
    assert result.text == ANSWER


def test_a_very_loose_count_is_no_cut_where_the_program_says_the_model_holds_it_all(env, server):  # noqa: F811
    server.holds, server.says = 60_000, LOADED
    server.count = lambda kept, sent: {"prompt_tokens": sent // 4, "completion_tokens": 9}
    env, _ = on_server(env, server)
    result, _, _ = Router(env[1], env[2], env={}, now=env[3]).call(a_read(env), request_id=None)
    assert result.text == ANSWER


def test_a_cut_run_with_a_cached_part_is_still_a_cut_on_the_persons_own_computer():
    task = AiTask("notes", "", "x" * 120_000, "", {})
    cut = AiResult(text="", model_served="", seconds=0.0, input_tokens=15_000, cached_input_tokens=15_000)
    assert read_size.was_cut(task, cut, 0.6, own=True)
    assert not read_size.was_cut(task, cut, 0.6, own=False)
    assert not read_size.was_cut(task, cut, 0.0, own=True)  # turned off


# ---- what a service says of itself ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (
            400,
            {"message": "request (31000 tokens) exceeds the available context size (4096 tokens)"},
        ),
        (400, {"message": "too big", "type": "exceed_context_size_error"}),
        (400, {"message": "the prompt is longer than the context length currently available to the model"}),
        (400, {"message": "x", "code": "context_length_exceeded"}),
        (500, {"message": "The number of tokens to keep from the initial prompt is greater than the context length"}),
    ],
)
def test_a_refusal_for_length_is_its_own_kind_of_failure(status, error):
    settings = ProviderSettings(adapter=GENERIC_ADAPTER, base_url="http://localhost:1/v1", models={"a": "a"})
    classify_http_error = sys.modules[ADAPTERS[GENERIC_ADAPTER].__module__].classify_http_error
    assert classify_http_error(httpx.Response(status, json={"error": error}), settings).kind == TOO_LONG


def test_the_most_a_model_could_take_is_never_read_as_its_size(server):
    adapter = ADAPTERS[GENERIC_ADAPTER](settings_of(server), None)
    assert adapter.context_size(MODEL) is None
    server.says = COPIES
    assert adapter.context_size(MODEL) == 4096
