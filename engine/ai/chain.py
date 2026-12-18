"""A tier's effective chain of accounts (design 6.16): its main account and model, then each backup the router can
actually try, each distinct account and model once.

One function, read by the router, the backup checks and Today's check lines, and what borrowing waits on, so none of
them sees a backup the others don't. A backup entry naming exactly the account and model already in the chain (the
main one included) is left out: it is not another way to do the work. A different model of the same account is kept,
since a model can be retired, overloaded or unable to do something while another model of the account can. Whether a
backup covers the work when the whole account is out (the "has a backup" summary) is another question, answered by
different accounts only (`engine.ai.backup_cover`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Link:
    """One place in a tier's chain. `place` 0 is the main account."""

    tier: str
    place: int
    ref: str
    provider: str
    model_key: str

    @property
    def backup(self) -> bool:
        return self.place > 0


def effective_chain(cfg: Any, tier: str) -> list[Link]:
    """The tier's main reference, then its backups, each "provider/model" once, in the order they are tried. Entries
    naming an account that isn't set up are kept (the router says why it can't use them). Nothing about permissions,
    checks or pauses is judged here: those stay with the router and the checks."""
    settings = cfg.ai.tiers.get(tier)
    if settings is None or not settings.use:
        return []
    links: list[Link] = []
    seen: set[str] = set()
    for ref in [settings.use, *settings.fallback]:
        if not ref or ref in seen:
            continue
        seen.add(ref)
        provider, _, model_key = ref.partition("/")
        links.append(Link(tier, len(links), ref, provider, model_key))
    return links
