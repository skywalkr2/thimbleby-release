"""The questions about people Today asks: who something is from, which side it or they are on, and whether two entries
are one person. All that stand are there at once, each a line of its own; the screen puts more than a few in one group
(design 6.7, 7.7)."""

from __future__ import annotations

from typing import Any

from engine import likely_same, whose

Question = whose.Ask | likely_same.Ask


def standing(store: Any, cfg: Any, view: Any = None) -> list[Question]:
    """Every question about people that stands, in the order they are asked in: who something is from, those about the
    most items first, then whether two are one person. A sender the first asks about is not asked about by the
    second."""
    view = view if view is not None else store.read()
    who = whose.asks(store, cfg, view)
    return [*who, *likely_same.unasked(likely_same.asks(store, cfg, view), {a.address.casefold() for a in who} - {""})]
