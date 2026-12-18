"""Adapter for any endpoint that speaks the widely used chat-completions format.

Many vendors offer such an endpoint, as do aggregators and local model servers, so one adapter covers them: it needs a
base URL, a key (except for local servers) and model ids, all from config.
"""

from __future__ import annotations

import base64
import ipaddress
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from engine.ai.task import AiError, AiResult, AiTask, ModelInfo, says_no_allowed_model, says_no_credit, says_retired


class OpenAICompatibleAdapter:
    name = "openai-compatible"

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
            timeout=settings.timeout_seconds,
            transport=transport,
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
        started = time.monotonic()
        try:
            response = self._client.post("/chat/completions", json=body)
        except httpx.TimeoutException as err:
            raise AiError("timeout", str(err)) from None
        except httpx.TransportError as err:
            raise transport_error(err, self.settings.base_url) from None
        seconds = time.monotonic() - started
        if response.status_code >= 400:
            raise classify_http_error(response, self.settings)
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            text = message.get("content") or ""
            finish = data["choices"][0].get("finish_reason")
            truncated = finish == "length"
            refusal = message.get("refusal") if isinstance(message.get("refusal"), str) else None
        except (ValueError, KeyError, IndexError, TypeError):
            raise AiError("invalid_output", "the response wasn't in the expected format") from None
        usage = data.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        return AiResult(
            text=text,
            model_served=str(data.get("model") or model),
            seconds=seconds,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            upstream=data.get("provider"),
            truncated=truncated,
            refused=bool(refusal and refusal.strip()) or finish in REFUSAL_STOPS,
            refusal=(refusal or "").strip() or (REFUSAL_STOPS.get(finish) if finish else None),
            cached_input_tokens=details.get("cached_tokens") if isinstance(details, dict) else None,
        )

    def identity(self) -> None:
        """Not applicable: the account is a key, not a sign-in of a person."""
        return None

    def transcribe(self, task: AiTask, model: str) -> AiResult:
        """Turn the task's voice note into text through the endpoint's speech-to-text path. Only called for a model the
        account lists as taking speech (`transcribe_models`); the answer is the words spoken."""
        audio = task.audio
        assert audio is not None
        started = time.monotonic()
        try:
            response = self._client.post(
                "/audio/transcriptions",
                data={"model": model, "response_format": "json"},
                files={"file": (audio.name, audio.data, audio.media_type)},
            )
        except httpx.TimeoutException as err:
            raise AiError("timeout", str(err)) from None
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
                reads_images = "image" in input_modalities if isinstance(input_modalities, list) else None
                out[item["id"]] = ModelInfo(
                    context_tokens=_int(item.get("context_length")),
                    max_output_tokens=_int(top.get("max_completion_tokens")),
                    input_per_million=_per_million(pricing.get("prompt")),
                    output_per_million=_per_million(pricing.get("completion")),
                    cached_input_per_million=_per_million(pricing.get("input_cache_read")),
                    released=_released(item.get("created")),
                    retired=_listed_retired(item),
                    chat=_listed_chat(item),
                    reads_images=reads_images,
                )
            if more is None or more == after or len(out) == before:
                break
            after = more
        return out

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
    try:
        body = response.json()
    except ValueError:
        return {}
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


def classify_http_error(response: httpx.Response, settings: Any = None, *, listing: bool = False) -> AiError:
    """Turn an HTTP error into an error kind from the status code, headers and the error body's own code, never from
    its wording. `listing` says it answered the request for the model list, which takes no arguments; with the
    account's settings, a service that answers a refused key with a status that also means any other bad request is
    read by the account's reason codes, or by the status alone on the model list."""
    status = response.status_code
    detail = f"HTTP {status}: {response.text[:500]}"
    retry_after = _retry_after(response)
    if status in (400, 403) and _refusal_code(response):
        return AiError("refused", detail)
    if status in (400, 402, 403, 429) and says_no_credit(f"{_error_code(response)} {_error_message(response)}"):
        return AiError("quota", detail)  # no credit left: a limit with no reset, never retried
    if status in (401, 403):
        return AiError("auth", detail)
    if settings is not None:
        if listing and status in getattr(settings, "key_refused_status_on_models", []):
            return AiError("auth", detail)
        if status == 400 and _key_refused_by_reason(response, getattr(settings, "auth_reasons", [])):
            return AiError("auth", detail)
    if status in (400, 403, 404) and says_no_allowed_model(_error_message(response)):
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
    """A call that got no answer, from the kind of transport failure: no connection could be made at all (the name
    didn't resolve, or the connection couldn't be opened) is `offline`; any other break in the exchange is
    `provider_down`. A connection refused by a server on this computer is no loss of network: that server is not
    running, so it is `provider_down`."""
    no_connection = isinstance(err, httpx.ConnectError) and not (base_url and is_local(base_url))
    return AiError("offline" if no_connection else "provider_down", str(err))


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
