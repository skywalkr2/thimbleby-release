"""How much a model has to hold at once to read one ordinary message, whether a run was cut, and what to tell the person
when the model holds too little (design 6.16, "A packet that fits the model's window").

A program that runs a model on the person's own computer may keep only part of a request that is longer than the
model's context length, without saying so. What a read needs is counted here, in one place, from the packet the app
really builds (`engine.packet.ordinary_task`), so the check of an account, a run and the screens say the same number."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.ai.calibration import Calibration, estimate_tokens, scaled
from engine.ai.data_path import LOCAL, NETWORK, of_address
from engine.ai.task import AiResult, AiTask

#: No model holds less than this, so a shorter request can't have been cut, whatever a service counted.
NEVER_CUT_BELOW = 1000
#: Room left over what an ordinary read takes, since a read grows with the people, rules and open items it is sent: the
#: length a person is told to set has it, and a request inside it is still an ordinary read.
ROOM = 1.2
#: How many of the latest answered reads show how long a read has become in this workspace.
LATEST_READS = 20


@dataclass(frozen=True)
class ReadSize:
    """One ordinary read, in the app's own token count: what is sent, and the most its answer may use."""

    task: AiTask
    sent: int

    def on(self, calibration: Calibration | None = None) -> int:
        """The context length it needs on an account, by how that account's model counts."""
        return scaled(self.sent, calibration) + self.task.max_output


def ordinary(store: Any, cfg: Any) -> ReadSize:
    """What reading one message of ordinary length takes in this workspace: the packet such a message makes, or the
    middle one of the latest reads when those have grown longer with what the app has learned."""
    from engine.packet import ordinary_task
    from engine.workspace import Workspace

    task = ordinary_task(Workspace(store.path.parent), store, cfg, cfg.watch.estimate_message_chars)
    latest = sorted(store.read().sent_sizes(task.kind, LATEST_READS))
    chars = max(task.size, latest[len(latest) // 2] if latest else 0)
    return ReadSize(task, estimate_tokens(chars))


def on_own_machine(settings: Any) -> bool:
    """Whether an account's model runs on this computer or the person's own network, where its size is theirs to set."""
    path = of_address(getattr(settings, "base_url", None))
    return path.path == LOCAL or path.detail == NETWORK


def was_cut(task: AiTask, result: AiResult, share: float, *, own: bool) -> bool:
    """Whether the service counted far fewer tokens than it was sent: less than `share` of the app's own count, which no
    way of counting text explains. The account's measured ratio is left out on purpose, since an earlier cut run may
    have moved it. A service that reports nothing, or zero, shows nothing. Cached tokens are part of the count by
    this format's rules; a hosted service that may count them apart gets the benefit of the doubt."""
    sent = estimate_tokens(task.size)
    counted = result.input_tokens or 0
    if task.audio is not None or counted <= 0 or sent < NEVER_CUT_BELOW:
        return False
    if not own:
        counted += result.cached_input_tokens or 0
    return counted < share * sent


def shown(tokens: int) -> str:
    """A needed length as a person would set it: rounded up to the next thousand."""
    return f"{-(-tokens // 1000) * 1000:,}"


def advice(cfg: Any, settings: Any, needs: int) -> str:
    """What to change so the model holds `needs` with some room (`ROOM`): where the account's own program sets it, by
    the catalog's words, else words for any program; a hosted service's model can only be changed for another."""
    from engine.setup import known_endpoints
    from engine.sides import word

    size = shown(round(needs * ROOM))
    if not on_own_machine(settings):
        return word(cfg, "context.advice_hosted").format(needs=size)
    address = (settings.base_url or "").rstrip("/")
    kinds = known_endpoints()
    entry = next((e for e in kinds if settings.kind and e["id"] == settings.kind), None) or next(
        (e for e in kinds if e["base_url"].rstrip("/") == address), None
    )
    where = (entry or {}).get("context_hint") or word(cfg, "context.where")
    return word(cfg, "context.advice").format(where=where, needs=size)


def too_small(cfg: Any, settings: Any, needs: int, has: int | None = None) -> str:
    """The plain words for a model that can't hold one ordinary read: its size where it is known, what a read needs
    and what to change."""
    from engine.sides import word

    said = word(cfg, "context.cut" if has is None else "context.too_small")
    return said.format(has=f"{has or 0:,}", needs=shown(needs), advice=advice(cfg, settings, needs))
