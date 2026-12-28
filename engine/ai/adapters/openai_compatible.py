"""Adapter for any endpoint that speaks the widely used chat-completions format.

Many vendors offer such an endpoint, as do aggregators and local model servers, so one adapter covers them: it needs a
base URL, a key (except for local servers) and model ids, all from config.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import math
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from engine.ai.adapters.own_keys import hides_own_keys
from engine.ai.adapters.streaming import (
    BROKE_OFF,
    Silence,
    ask,
    broke_off,
    call_limits,
    events,
    streams,
    too_slow,
    wait_limits,
)
from engine.ai.data_path import LOCAL, NETWORK, of_address
from engine.ai.task import (
    AiError,
    AiResult,
    AiTask,
    ModelInfo,
    refuses_the_model,
    says_no_allowed_model,
    says_no_credit,
    says_retired,
    says_too_long,
)
from engine.ai.tls import certificate_problem, trusted


@hides_own_keys
class OpenAICompatibleAdapter:
    name = "openai-compatible"
    #: A service that speaks this format may drop part of a request that is too long and answer the rest, so a run's
    #: count of what it read is compared with what was sent.
    may_cut = True

    def __init__(self, settings: Any, secret: str | None = None, *, transport: httpx.BaseTransport | None = None):
        if not settings.base_url:
            raise AiError("other", "this account has no base_url")
        self.settings = settings
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        self._client = httpx.Client(
            base_url=settings.base_url.rstrip("/"),
            headers=headers,
            timeout=wait_limits(settings),
            transport=transport,
            verify=trusted(),
        )

    def run(self, task: AiTask, model: str) -> AiResult:
        if task.audio is not None:
            return self.transcribe(task, model)
        user_content: str | list[dict[str, Any]] = task.request
        if task.image is not None:
            encoded = base64.b64encode(task.image.data).decode("ascii")
            user_content = [
                {"type": "text", "text": task.request},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{task.image.media_type};base64,{encoded}"},
                },
            ]
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": task.instructions + "\n\n" + task.stable},
                {"role": "user", "content": user_content},
            ],
            getattr(self.settings, "max_tokens_param", "max_tokens"): task.max_output,
        }
        if getattr(self.settings, "send_temperature", True):
            body["temperature"] = task.temperature
        if self.settings.json_mode and task.output == "json":
            body["response_format"] = {"type": "json_object"}
        effort_param = getattr(self.settings, "effort_param", "")
        if effort_param and task.effort:
            body[effort_param] = task.effort
        if streams(self.settings):
            body["stream"] = True
            if getattr(self.settings, "stream_usage", True):
                body["stream_options"] = {"include_usage": True}
        started = time.monotonic()
        answer, left_out = ask(
            self._client,
            "/chat/completions",
            body,
            self.settings,
            task,
            refused=lambda response: classify_http_error(response, self.settings, model=model),
            streamed=lambda response, silence: _streamed_answer(response, silence, self.settings, model),
            whole=_whole_answer,
            broken=lambda err: transport_error(err, self.settings.base_url),
        )
        seconds = time.monotonic() - started
        usage = answer.usage
        details = usage.get("prompt_tokens_details") or {}
        refusal, finish = answer.refusal, answer.finish
        return AiResult(
            text=answer.text,
            model_served=str(answer.model or model),
            seconds=seconds,
            input_tokens=_whole_prompt(usage),
            output_tokens=usage.get("completion_tokens"),
            upstream=answer.provider,
            truncated=finish == "length",
            refused=bool(refusal and refusal.strip()) or finish in REFUSAL_STOPS,
            refusal=(refusal or "").strip() or (REFUSAL_STOPS.get(finish) if finish else None),
            cached_input_tokens=details.get("cached_tokens") if isinstance(details, dict) else None,
            cache_write_tokens=_int(details.get("cache_write_tokens")) if isinstance(details, dict) else None,
            left_out=left_out,
        )

    def identity(self) -> None:
        """Not applicable: the account is a key, not a sign-in of a person."""
        return None

    def transcribe(self, task: AiTask, model: str) -> AiResult:
        """Turn the task's voice note into text through the endpoint's speech-to-text path. Only called for a model the
        account lists as taking speech (`transcribe_models`); the answer is the words spoken."""
        audio = task.audio
        assert audio is not None
        started, limits = time.monotonic(), call_limits(self.settings, task)
        try:
            response = self._client.post(
                "/audio/transcriptions",
                data={"model": model, "response_format": "json"},
                files={"file": (audio.name, audio.data, audio.media_type)},
                timeout=limits,
            )
        except httpx.TimeoutException as err:
            raise too_slow(self.settings, err, limits.read or 0.0) from None
        except httpx.TransportError as err:
            raise transport_error(err, self.settings.base_url) from None
        seconds = time.monotonic() - started
        if response.status_code >= 400:
            raise classify_http_error(response, self.settings)
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError):
            raise AiError("invalid_output", "the response wasn't in the expected format") from None
        if not isinstance(text, str):
            raise AiError("invalid_output", "the response wasn't in the expected format")
        return AiResult(text=text.strip(), model_served=model, seconds=seconds)

    def catalog(self) -> dict[str, ModelInfo]:
        """The account's model list, with context size and prices where the endpoint publishes them; empty when it
        can't be read.

        Endpoints that list models without prices still give their ids; prices then come from config. Per-token prices
        in the listing are turned into prices per million tokens."""
        try:
            return self.list_models()
        except AiError:
            return {}

    def list_models(self) -> dict[str, ModelInfo]:
        """The model list, raising `AiError` with the kind of failure (a key not accepted, the service down or not
        there) instead of returning nothing, so a setup screen can say what went wrong."""
        out: dict[str, ModelInfo] = {}
        after: str | None = None
        for _ in range(max(1, getattr(self.settings, "model_list_pages", 10))):
            items, more = self._model_page(after)
            before = len(out)
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
                top = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
                arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
                input_modalities = arch.get("input_modalities")
                if not isinstance(input_modalities, list):
                    input_modalities = item.get("input_modalities")
                running = _int(item["meta"].get("n_ctx")) if isinstance(item.get("meta"), dict) else None
                reads_images = "image" in input_modalities if isinstance(input_modalities, list) else None
                out[item["id"]] = ModelInfo(
                    context_tokens=running or _int(item.get("context_length")),
                    context_running=running is not None,  # llama.cpp's server gives the size it was started with
                    max_output_tokens=_int(top.get("max_completion_tokens")),
                    input_per_million=_per_million(pricing.get("prompt")),
                    output_per_million=_per_million(pricing.get("completion")),
                    cached_input_per_million=_per_million(pricing.get("input_cache_read")),
                    cache_write_per_million=_per_million(pricing.get("input_cache_write")),
                    released=_released(item.get("created")),
                    retired=_listed_retired(item),
                    chat=_listed_chat(item),
                    reads_images=reads_images,
                )
            if more is None or more == after or len(out) == before:
                break
            after = more
        if self._own_machine():
            sizes = self._running_sizes()
            for name, info in out.items():
                out[name] = replace(info, context_tokens=sizes.get(name, info.context_tokens), context_running=True)
        return out

    def context_size(self, model: str) -> int | None:
        """How much the model holds at once: the size it runs with now where its program says so, else the size the
        listing gives. None when nothing says."""
        info = self.catalog().get(model)
        if info is not None and info.context_tokens:
            return info.context_tokens
        return self._running_sizes().get(model)  # a name the listing spells another way

    def _running_sizes(self) -> dict[str, int]:
        """The context length each model runs with now, by its id in the model list, from the local servers that say it
        in an interface of their own beside this one: Ollama lists its loaded models with theirs, and LM Studio the
        loaded copies of each model (the smallest counts, since any copy may answer). A model that isn't loaded has
        none, and the most a model could take is never read as its size. Only a service on this computer or the
        person's own network is asked."""
        if not self._own_machine():
            return {}
        root = self.settings.base_url.rstrip("/").removesuffix("/v1")
        found: dict[str, int] = {}
        loaded = self._own_list(f"{root}/api/ps")
        if loaded is not None:
            for item in loaded:
                size, name = _int(item.get("context_length")), item.get("model") or item.get("name")
                if size and isinstance(name, str):
                    found[name] = size
                    found[name.removesuffix(":latest")] = size
            return found
        for item in self._own_list(f"{root}/api/v1/models") or []:
            copies = item.get("loaded_instances")
            for copy in copies if isinstance(copies, list) else []:
                config = copy.get("config") if isinstance(copy, dict) else None
                size = _int(config.get("context_length")) if isinstance(config, dict) else None
                for name in {item.get("key"), copy.get("id") if isinstance(copy, dict) else None}:
                    if size and isinstance(name, str):
                        found[name] = min(size, found.get(name, size))
        return found

    def _own_machine(self) -> bool:
        path = of_address(self.settings.base_url)
        return path.path == LOCAL or path.detail == NETWORK

    def _own_list(self, address: str) -> list[dict[str, Any]] | None:
        """The `models` of a local server's own interface, or None when it has no such page."""
        try:
            response = self._client.get(address, timeout=OWN_PAGE_SECONDS)
            items = response.json().get("models") if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else None

    def _model_page(self, after: str | None) -> tuple[list[Any], str | None]:
        """One page of the model list and, when the service says more follow, the id to ask for the page after."""
        try:
            response = self._client.get("/models", params={"after_id": after} if after else None)
        except httpx.TimeoutException as err:
            raise AiError("timeout", str(err)) from None
        except httpx.TransportError as err:
            raise transport_error(err, self.settings.base_url) from None
        if response.status_code >= 400:
            raise classify_http_error(response, self.settings, listing=True)
        try:
            body = response.json()
            items = body.get("data") or []
            last = body.get("last_id")
            more = last if body.get("has_more") is True and isinstance(last, str) and last else None
        except (ValueError, AttributeError):
            raise AiError("invalid_output", "the model list wasn't in the expected format") from None
        return (items if isinstance(items, list) else []), more


#: How long a local server has to answer a question about itself.
OWN_PAGE_SECONDS = 5.0


def _whole_prompt(usage: dict[str, Any]) -> int | None:
    """The tokens of the whole prompt, the part served from a cache included. A service that reports more cached tokens
    than prompt tokens counts them apart, so the two are added up."""
    counted = usage.get("prompt_tokens")
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if isinstance(counted, int) and isinstance(cached, int) and cached > counted:
        return counted + cached
    return counted


@dataclass
class _Answer:
    """What one chat-completions answer said, whether it came whole or as it was written."""

    text: str = ""
    finish: str | None = None
    refusal: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    model: str | None = None
    provider: str | None = None


def _whole_answer(response: httpx.Response) -> _Answer:
    """An answer that came in one piece."""
    try:
        data = response.json()
        message = data["choices"][0]["message"]
        text = message.get("content") or ""
        finish = data["choices"][0].get("finish_reason")
        failed = data["choices"][0].get("error")
        refusal = message.get("refusal") if isinstance(message.get("refusal"), str) else None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise AiError("invalid_output", "the response wasn't in the expected format") from None
    if failed or finish == BROKE_OFF:
        raise broke_off(failed)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return _Answer(text, finish, refusal, usage, data.get("model"), data.get("provider"))


def _streamed_answer(response: httpx.Response, silence: Silence, settings: Any, model: str) -> _Answer:
    """An answer sent as it was written: the first choice's parts put together, its finish, and the token counts from
    whichever part carried them. An error sent in the middle is read like an error answer; an answer that stopped
    before its finish was sent, or whose choice carries an error or finished with one, is a broken exchange. The answer
    has started with its first words, thinking included; an opening part with none says nothing yet."""
    answer = _Answer()
    text: list[str] = []
    refusal: list[str] = []
    done = False
    for _, data in events(response, silence):
        if data.strip() == "[DONE]":
            done = True
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            raise AiError("invalid_output", "the response wasn't in the expected format") from None
        if not isinstance(chunk, dict):
            raise AiError("invalid_output", "the response wasn't in the expected format")
        if chunk.get("error"):
            raise classify_http_error(_error_answer(response, chunk), settings, model=model)
        answer.model = chunk.get("model") or answer.model
        answer.provider = chunk.get("provider") or answer.provider
        usage = chunk.get("usage")
        extra = chunk.get("x_groq")
        if not isinstance(usage, dict) and isinstance(extra, dict):
            usage = extra.get("usage")
        if isinstance(usage, dict) and usage:
            answer.usage = usage
        for choice in chunk.get("choices") or []:
            if not isinstance(choice, dict) or choice.get("index", 0) != 0:
                continue
            if choice.get("error") or choice.get("finish_reason") == BROKE_OFF:
                raise broke_off(choice.get("error"))
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            if any(value for key, value in delta.items() if key != "role"):
                silence.started()
            if isinstance(delta.get("content"), str):
                text.append(delta["content"])
            if isinstance(delta.get("refusal"), str):
                refusal.append(delta["refusal"])
            if choice.get("finish_reason"):
                answer.finish = str(choice["finish_reason"])
    if not done and answer.finish is None:
        raise AiError("provider_down", "the answer stopped before it was complete")
    answer.text = "".join(text)
    answer.refusal = "".join(refusal) or None
    return answer


def _error_answer(response: httpx.Response, chunk: dict[str, Any]) -> httpx.Response:
    """An error sent in the middle of an answer, as the error answer it stands for: its own status code when it gives
    one, else a broken exchange at the service."""
    error = chunk.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    status = code if isinstance(code, int) and 400 <= code <= 599 else 502
    kept = {k: v for k, v in response.headers.items() if k.lower() == "retry-after"}
    return httpx.Response(status, json={"error": error}, headers=kept, request=response.request)


def _listed_retired(item: dict[str, Any]) -> bool | None:
    """True when the listing itself marks the model retired (a `deprecated` flag); otherwise nobody said."""
    return True if item.get("deprecated") is True else None


def _listed_chat(item: dict[str, Any]) -> bool | None:
    """Whether the listing says the model answers in text: its output kinds when it lists them, else nobody said."""
    arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    kinds = arch.get("output_modalities") if isinstance(arch.get("output_modalities"), list) else None
    if kinds is None:
        kinds = item.get("output_modalities") if isinstance(item.get("output_modalities"), list) else None
    return ("text" in kinds) if kinds else None


def _released(value: Any) -> str | None:
    """The moment the list says a model was made (seconds since 1970) as ISO text, or None when it gives none."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _per_million(value: Any) -> float | None:
    try:
        per_token = float(value)
    except (TypeError, ValueError):
        return None
    return round(per_token * 1_000_000, 6) if per_token >= 0 else None


#: Stop reasons that mean the provider's own filter stopped the answer, with what to tell the person.
REFUSAL_STOPS = {"content_filter": "the provider's content filter stopped the answer"}
#: Error codes or types in a provider's error body that mean it refused the request under its own policy.
REFUSAL_CODES = {
    "content_filter",
    "content_policy_violation",
    "moderation",
    "safety",
    "responsible_ai_policy_violation",
}


def _error_body(response: httpx.Response) -> dict[str, Any]:
    """The error object of an error answer. Some services wrap the whole body in a list of one object; that object is
    read as the body."""
    try:
        body = response.json()
    except ValueError:
        return {}
    if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
        body = body[0]
    if not isinstance(body, dict):
        return {}
    error = body.get("error")
    if isinstance(error, dict):
        return error
    # The sentence can be the error itself, with the code beside it rather than inside it.
    if isinstance(error, str):
        found: dict[str, Any] = {"message": error}
        for key in ("code", "type"):
            value = body.get(key)
            if isinstance(value, str):
                found[key] = value
        return found
    return {}


def _error_message(response: httpx.Response) -> str:
    message = _error_body(response).get("message")
    return message if isinstance(message, str) else ""


def _error_code(response: httpx.Response) -> str:
    error = _error_body(response)
    return " ".join(str(error.get(key) or "") for key in ("code", "type"))


def _error_param(response: httpx.Response) -> str:
    param = _error_body(response).get("param")
    return param if isinstance(param, str) else ""


def _refusal_code(response: httpx.Response) -> bool:
    error = _error_body(response)
    return any(str(error.get(key, "")).lower() in REFUSAL_CODES for key in ("code", "type"))


def _key_refused_by_reason(response: httpx.Response, reasons: list[str]) -> bool:
    """Whether an error body's details carry one of the account's reason codes for a refused key. Only the structured
    `reason` of each detail is read, never the message and never the general status text."""
    details = _error_body(response).get("details")
    wanted = {r.lower() for r in reasons}
    return isinstance(details, list) and any(
        isinstance(d, dict) and str(d.get("reason", "")).lower() in wanted for d in details
    )


def classify_http_error(
    response: httpx.Response, settings: Any = None, *, listing: bool = False, model: str = ""
) -> AiError:
    """Turn an HTTP error into an error kind from the status code, headers and the error body's own code, never from
    its wording. `listing` says it answered the request for the model list, which takes no arguments; with the
    account's settings, a service that answers a refused key with a status that also means any other bad request is
    read by the account's reason codes, or by the status alone on the model list. `model` is the model the call asked
    for: a refusal (403) that says it is about the model is about that model only, never about the key."""
    status = response.status_code
    detail = f"HTTP {status}: {response.text[:500]}"
    retry_after = _retry_after(response)
    if status in (400, 403) and _refusal_code(response):
        return AiError("refused", detail)
    if status in (400, 402, 403, 429) and says_no_credit(f"{_error_code(response)} {_error_message(response)}"):
        return AiError("quota", detail)  # no credit left: a limit with no reset, never retried
    if (status in (400, 413, 422) or status >= 500) and says_too_long(_error_message(response), _error_code(response)):
        return AiError("too_long", detail)
    if status == 403 and refuses_the_model(
        _error_message(response), code=_error_code(response), param=_error_param(response), model=model
    ):
        return AiError("no_allowed_model", detail)
    if status in (401, 403):
        return AiError("auth", detail)
    if settings is not None:
        if listing and status in getattr(settings, "key_refused_status_on_models", []):
            return AiError("auth", detail)
        if status == 400 and _key_refused_by_reason(response, getattr(settings, "auth_reasons", [])):
            return AiError("auth", detail)
    if status in (400, 404) and says_no_allowed_model(_error_message(response)):
        return AiError("no_allowed_model", detail)
    if status in (400, 404, 410) and says_retired(_error_message(response)):
        return AiError("model_retired", detail)
    if status == 402:
        return AiError("quota", detail, retry_after=retry_after)
    if status == 429:
        return AiError("rate_limited", detail, retry_after=retry_after)
    if status >= 500:
        return AiError("provider_down", detail, retry_after=retry_after)
    return AiError("other", detail)


def is_local(base_url: str) -> bool:
    """Whether an account's address is on this computer: localhost or a loopback address."""
    host = (httpx.URL(base_url).host or "").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def transport_error(err: httpx.TransportError, base_url: str = "") -> AiError:
    """A call that got no answer, from the kind of transport failure: a service whose certificate this computer doesn't
    trust is `certificate` (found by the error's type, and never retried as a lost connection); no connection could be
    made at all (the name didn't resolve, or the connection couldn't be opened) is `offline`; any other break in the
    exchange is `provider_down`. A connection refused by a server on this computer is no loss of network: that server
    is not running, so it is `provider_down`."""
    failed = certificate_problem(err)
    if failed is not None:
        why = failed.verify_message or failed.reason or "it couldn't be checked"
        return AiError("certificate", f"the service's certificate isn't trusted by this computer: {why}", sent=False)
    no_connection = isinstance(err, httpx.ConnectError) and not (base_url and is_local(base_url))
    return AiError("offline" if no_connection else "provider_down", str(err))


#: The longest wait a Retry-After is taken at: one day. A longer one is read as one day.
MAX_RETRY_AFTER_SECONDS = 86400.0


def _retry_after(response: httpx.Response, now: datetime | None = None) -> float | None:
    """The wait a Retry-After header asks for, in seconds: a number of seconds, or an HTTP date. Only a finite number
    is read, and it is kept between zero and one day; anything else (not a number, infinite, or an unreadable date) is
    None, as if no wait was given."""
    value = (response.headers.get("retry-after") or "").strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - (now or datetime.now(UTC))).total_seconds()
    if not math.isfinite(seconds):
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECONDS)
