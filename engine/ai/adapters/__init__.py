"""AI adapters. Vendor and model names may appear only inside this package and in configuration."""

from __future__ import annotations

from typing import Any, Protocol

from engine.ai.adapters.anthropic_messages import AnthropicMessagesAdapter
from engine.ai.adapters.cli_agent import CliAgentAdapter
from engine.ai.adapters.openai_compatible import OpenAICompatibleAdapter
from engine.ai.adapters.stub import StubAdapter
from engine.ai.task import AiResult, AiTask
from engine.made_up import made_up_hidden


class Adapter(Protocol):
    """What every adapter does. Capabilities beyond `run` are optional methods the caller looks for: `catalog`,
    `program_version` and `lockdown_test` (a command-line agent), and `identity`, which returns the account a
    command-line agent runs as (or why that can't be told), and None for an adapter it doesn't apply to.

    Two capabilities serve the estimates (`engine/ai/calibration.py`): `count_tokens(task, model)` returns the tokens
    the service counts for a request without running it, and raises `CountNotOffered` when it can't; an adapter with no
    such method doesn't offer it (the app's own count stands). `adds_overhead = True` says the adapter's program adds
    its own text to every request, so the account check measures that fixed overhead from its small call.

    `may_cut = True` says a service it talks to may drop part of a request that is too long and answer the rest, so
    each run's count of what it read is compared with what was sent (`engine/ai/read_size.py`), and the account check
    asks `context_size(model)`, the size the model runs with now, or None when nothing says.

    A third capability serves the account's real cost (design 6.16, "What a provider actually charged"):
    `cost_report(day_from, day_to, ...)` returns a `CostReadout` of what the provider charged per UTC day, read with a
    billing key the account holds apart from its own (`billing_secret`, given to `make_adapter`), and `billing_keys()`
    lists the organization's keys to pick from. Only an adapter whose provider documents a report has them; nothing is
    inferred from an address or a vendor's name, and the other accounts show the app's own figure only.

    Speech-to-text is the capability of `run` on a task whose `audio` is set: the answer is the words spoken. A model
    takes it only when its catalog entry says so (`ModelInfo.transcribes`) or its account lists it
    (`transcribe_models`); the router never gives a voice note to any other, and an adapter that cannot do it raises
    `AiError` rather than guess. Image reading is the same for `image` tasks: only listed models receive a picture, and
    adapters that cannot send one refuse it."""

    name: str

    def run(self, task: AiTask, model: str) -> AiResult: ...


#: The adapter for a service that has none of its own: any endpoint that takes the common chat format.
GENERIC_ADAPTER = OpenAICompatibleAdapter.name

ADAPTERS: dict[str, type[Any]] = {
    StubAdapter.name: StubAdapter,
    OpenAICompatibleAdapter.name: OpenAICompatibleAdapter,
    AnthropicMessagesAdapter.name: AnthropicMessagesAdapter,
    CliAgentAdapter.name: CliAgentAdapter,
}


def make_adapter(name: str, settings: Any, secret: str | None, billing_secret: str | None = None) -> Adapter:
    """The adapter for an account. `billing_secret` is the account's billing key; only an adapter that offers
    `cost_report` is given it, and any other ignores it."""
    if name == StubAdapter.name and made_up_hidden():
        raise ValueError("the stand-in assistant isn't available here: add an AI account")
    try:
        cls = ADAPTERS[name]
    except KeyError:
        known = ", ".join(sorted(ADAPTERS))
        raise ValueError(f"no adapter called {name!r} is installed (installed: {known})") from None
    if billing_secret is not None and hasattr(cls, "cost_report"):
        return cls(settings, secret, billing_secret=billing_secret)
    return cls(settings, secret)
