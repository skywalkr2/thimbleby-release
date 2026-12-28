"""A service that repeats the key in its error never gets it kept (S-2877, design 6.16): each adapter takes the
account's own keys out of a failure's words, however it came, and the readable export covers one an earlier version
kept. Every key and service is made up."""

from __future__ import annotations

import json
import subprocess

import httpx
import pytest

from engine import dispatcher
from engine.ai.adapters import ADAPTERS, GENERIC_ADAPTER
from engine.ai.adapters.cli_agent import CliAgentAdapter
from engine.ai.adapters.own_keys import HIDDEN, without_keys
from engine.ai.adapters.stub import set_responder
from engine.ai.key_check import check_account
from engine.ai.router import Router
from engine.ai.task import AiError, AiTask
from engine.config.schema import AgentSettings, ProviderSettings
from engine.intake import hand_in
from engine.storage.export import export_data
from tests.test_cost_report_adapter import NATIVE, read
from tests.test_pipeline import NOW
from tests.test_pipeline import env as env

KEY, BILLING = 'Made-up/Key+4208"x', "MadeUpBilling0937"
WORDS = "Account not recognized"
HOST = "ai.example"
ADDRESS = f"https://{HOST}/v1"
TASK = AiTask("notes", "i", "s", "r", {}, output="text")
HTTP = [GENERIC_ADAPTER, NATIVE["adapter"]]


def service(name, answer, **settings):
    """An account of the adapter `name` whose service gives `answer`, or fails as a connection does."""

    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    account = ProviderSettings(adapter=name, base_url=ADDRESS, models={"m": "m"}, **settings)
    return ADAPTERS[name](account, KEY, transport=httpx.MockTransport(handler))


def refusal(said: str, status: int = 401) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": f"{WORDS}: {said}"}})


def told(call, *args) -> AiError:
    with pytest.raises(AiError) as failed:
        call(*args)
    err = failed.value
    for said in (err.detail, str(err), repr(err), err.hint or ""):
        assert KEY not in said and json.dumps(KEY)[1:-1] not in said and BILLING not in said
    return err


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500])
@pytest.mark.parametrize("name", HTTP)
def test_no_failure_of_a_service_says_the_key_and_the_reason_stays(name, status):
    err = told(service(name, refusal(KEY, status)).run, TASK, "m")
    assert WORDS in err.detail and HIDDEN in err.detail and f"HTTP {status}" in err.detail


@pytest.mark.parametrize("name", HTTP)
def test_nor_one_that_comes_in_an_answer_already_under_way(name):
    data = json.dumps({"type": "error", "error": {"message": f"{WORDS}: {KEY}"}})
    stream = httpx.Response(200, text=f"event: error\ndata: {data}\n\n", headers={"content-type": "text/event-stream"})
    err = told(service(name, stream).run, TASK, "m")
    assert WORDS in err.detail and HIDDEN in err.detail


@pytest.mark.parametrize("name", HTTP)
def test_nor_one_of_the_connection_or_of_the_list_of_models(name):
    assert HIDDEN in told(service(name, httpx.ConnectError(f"Illegal header value {KEY!r}")).run, TASK, "m").detail
    assert HIDDEN in told(service(name, refusal(KEY)).list_models).detail


@pytest.mark.parametrize("name", HTTP)
@pytest.mark.parametrize("before", range(440, 501, 5))
def test_a_key_the_text_was_cut_through_leaves_no_part_worth_having(name, before):
    err = told(service(name, httpx.Response(401, text="x" * before + KEY)).run, TASK, "m")
    assert KEY[:6] not in err.detail


def test_the_billing_key_is_kept_out_too():
    from tests.test_cost_report_adapter import adapter_with

    adapter = adapter_with(lambda _r: refusal(BILLING), billing=BILLING)
    assert HIDDEN in told(lambda: read(adapter)).detail
    assert HIDDEN in told(adapter.billing_keys).detail


@pytest.mark.parametrize("mode", ["error stream", "flagged answer", "identity"])
def test_an_agent_program_that_prints_its_key(mode):
    said = f"{WORDS}: {KEY}"
    flagged = json.dumps({"failed": True, "result": said})
    agent = AgentSettings(
        command=["python3"],
        key_env="MADE_UP_KEY",
        identity_command=["python3", "whoami"],
        output_json=mode == "flagged answer",
        output_fields={"text": "result", "error_flag": "failed"},
    )

    def runner(args, **_):
        if mode == "flagged answer":
            return subprocess.CompletedProcess(args, 0, stdout=flagged, stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr=said)

    account = ProviderSettings(adapter=CliAgentAdapter.name, models={"m": "m"}, agent=agent)
    adapter = CliAgentAdapter(account, KEY, runner=runner)
    if mode == "identity":
        assert KEY not in adapter.identity().reason and HIDDEN in adapter.identity().reason
    else:
        assert WORDS in told(adapter.run, TASK, "m").detail


def test_the_check_of_a_new_account_says_why_without_the_key(env):
    _, cfg, store = env
    provider = ProviderSettings(adapter=GENERIC_ADAPTER, base_url=ADDRESS, models={"m": "m"})
    found = check_account(
        cfg, {}, provider, KEY, store=store, adapter_factory=lambda *_: service(GENERIC_ADAPTER, refusal(KEY, 418))
    )
    assert not found.ok and WORDS in str(found) and KEY not in str(found)


def test_a_short_key_goes_only_as_a_word_of_its_own():
    assert without_keys("none was sent, nonetheless", ["none", None, ""]) == f"{HIDDEN} was sent, nonetheless"


def _exported(store, folder) -> str:
    return "\n".join(p.read_text("utf-8") for p in export_data(store, folder) if p.is_file())


def test_nothing_kept_of_a_refused_run_holds_it(env, tmp_path):
    ws, cfg, store = env
    router = Router(cfg, store, env={}, adapter_factory=lambda *_: service(GENERIC_ADAPTER, refusal(KEY)))
    request = hand_in(ws, store, note="Order the pots", now=NOW).request
    dispatcher.process(ws, store, cfg, router, request, now=NOW)
    run = next(r.data for r in store.read().list("run") if r.data["request"] == request)
    assert run["error_kind"] == "auth" and WORDS in run["error_detail"]
    kept = json.dumps([r.data for k in store.read().kinds() for r in store.read().list(k)] + store.read().ledger())
    for text in (kept, _exported(store, tmp_path / "out")):
        assert KEY not in text and json.dumps(KEY)[1:-1] not in text


@pytest.mark.parametrize(
    "kind,status,typed",
    [
        ("auth", 401, "sunflower"),  # a plain word pasted by mistake: nothing in it looks like a key
        ("auth", 401, "MadeUpOldKey20250711x"),
        ("other", 400, "MadeUpOldKey20250711x"),
    ],
)
def test_the_export_covers_one_an_earlier_version_kept_though_it_was_changed_since(env, tmp_path, kind, status, typed):
    ws, cfg, store = env

    def as_before(_task):
        raise AiError(kind, f'HTTP {status}: {{"error": {{"message": "{WORDS}: {typed}"}}}}')

    set_responder(as_before)
    request = hand_in(ws, store, note="Order a sunflower and the pots", now=NOW).request
    for _ in range(3):
        dispatcher.process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    waiting = store.read().get("request", request).data["waiting"]
    kept = [r.data["error_detail"] for r in store.read().list("run") if r.data["request"] == request]
    assert all(typed in said for said in (kept if kind == "auth" else [waiting, *kept])) and kept
    out = _exported(store, tmp_path / "out")
    assert f"recognized: {typed}" not in out and f"HTTP {status}" in out
    assert "Order a sunflower and the pots" in out, "the person's own words stay"


@pytest.mark.parametrize("typed", [KEY, "apricotrose"])
def test_the_export_covers_what_a_program_without_a_status_said_of_a_refused_key(env, tmp_path, typed):
    """A program on this computer gives no HTTP status, and an earlier version kept its words as they came (A10)."""
    ws, cfg, store = env

    def refused(_task):
        raise AiError("auth", f"Login rejected for {typed}")

    set_responder(refused)
    request = hand_in(ws, store, note="Pick up the apricots", now=NOW).request
    dispatcher.process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    assert any(typed in (r.data.get("error_detail") or "") for r in store.read().list("run"))
    out = _exported(store, tmp_path / "readable")
    assert typed not in out and "Login rejected" not in out
    assert '"error_kind": "auth"' in out and "Pick up the apricots" in out


def test_the_export_covers_an_accounts_key_wherever_it_stands(env, tmp_path, monkeypatch):
    from engine.storage import Store, WriteContext

    ws, _, store = env
    monkeypatch.setenv("MADE_UP_KEY", "FictionalRefApril42082")
    cfg = ws.config(env={}, flags={"ai.providers.stub.auth": "env:MADE_UP_KEY"})
    store.close()
    store = Store(ws.db_path, cfg=cfg)
    try:
        with store.transaction() as tx:
            text = "Try FictionalRefApril42082 again"
            tx.create("action", {"text": text, "owners": [{"person": "PER-1"}]}, WriteContext("pm", "trusted", "note"))
        assert "FictionalRefApril42082" not in _exported(store, tmp_path / "out")
    finally:
        store.close()


@pytest.mark.parametrize("said", ["auth", "denied"])
def test_a_word_a_service_said_is_left_in_the_persons_own_note(env, tmp_path, said):
    """Only the lines that repeat the service are covered in the export (A23)."""
    ws, cfg, store = env
    words = "The author denied the made-up claim."

    def refuse(_task):
        raise AiError("auth", said)

    set_responder(refuse)
    try:
        request = hand_in(ws, store, note=words, now=NOW).request
        dispatcher.process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)
    finally:
        set_responder(None)
    export_data(store, tmp_path / "data")
    (asked,) = [r for r in json.loads((tmp_path / "data" / "request.json").read_text("utf-8")) if r["id"] == request]
    runs = json.loads((tmp_path / "data" / "run.json").read_text("utf-8"))
    assert asked["note"] == words and f"({said})" not in json.dumps(asked)
    failed = [r for r in runs if r.get("error_detail")]
    assert failed and all(r["error_kind"] == "auth" and r["error_detail"] != said for r in failed)
