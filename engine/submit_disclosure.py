"""What a person is shown before they ask, hand in or say something (design 6.25, "Before submit"): the side the work is
bound to, what will be sent, the account that would answer, where that account's data goes, whether the work may cost
money and the amount above which the person is asked first.

It is worked out from the router's own choice of account and the pricing and data-path rules as they are, and it never
calls an AI account, creates a request or fetches a catalog. An account is named by its id in the settings (the screen
says its name there, never a model's). A price or a data path nobody declared is said as unknown, never guessed; with
no account set up for the work, none is named and the disclosure says so, never the first account as a stand-in.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from engine import provenance, sides
from engine.ai import pricing
from engine.ai.data_path import of_account
from engine.ai.router import LEVELS, Router

#: The kinds of work a disclosure is worked out for, and the task kind each one runs as.
KINDS = {"ask": "ask", "conversation": "ask", "hand_in": "notes"}

#: The kind of work an add-on's task kind is shown as; the task kind itself is named beside it.
TASK = "task"


@dataclass(frozen=True)
class Disclosure:
    kind: str
    #: For an add-on's kind of work: its namespaced name.
    task: str | None
    #: The side the work is bound to (the id of its top project), or None when it spans every side.
    side: str | None
    #: The side's name; for work on several sides, theirs, and for a record on none that can be told, words that say so.
    side_name: str | None
    spans_every_side: bool
    #: The record a conversation is about.
    record: tuple[str, str] | None
    #: The account that would answer, by its id in the settings; None when no account is set up for this work.
    account: str | None
    #: `local`, `remote` or `unknown`; None when there is no account.
    data_path: str | None
    #: `priced`, `flat` or `unknown`; None when there is no account.
    price_state: str | None
    confirm_above_usd: float
    #: Whether a run in this price state waits for the person's go for want of a price.
    go_needed: bool
    #: The level of privacy the work would carry, which decides the accounts that may read it.
    level: str
    #: When no account takes the work only because none that would may see its level: those accounts, by id.
    blocked: tuple[str, ...]
    #: How many older items from the workspace may be added to a conversation's message; zero for the others.
    history_results: int
    #: Why the work counts as that level (`chosen`, `side` or `record`), and for `side` the side's name; none when the
    #: level is only the kind of work's own.
    level_because: str | None = None
    level_side_name: str | None = None


def _level(store: Any, task: str, record: tuple[str, str] | None, sensitivity: str | None) -> str:
    """The data level the work would carry: its record's, raised by the person's own choice for what they hand in."""
    from engine.dispatcher import _data_level

    return _data_level(
        store,
        {
            "task": task,
            **({"about": {"kind": record[0], "id": record[1]}} if record else {}),
            **({"sensitivity": sensitivity} if sensitivity else {}),
        },
    )


def _price_known(cfg: Any, store: Any, catalogs: Any, provider: str, model_key: str, model_id: str) -> bool:
    """Whether the model has a price: the person's own in `ai.prices`, else the service's list from the kept catalog,
    which is only read here."""
    price = pricing.own_price(cfg, provider, model_key)
    if price is not None:
        return price.input_per_million is not None and price.output_per_million is not None
    info = catalogs.model(provider, model_id, lambda: {})
    return info is not None and info.input_per_million is not None and info.output_per_million is not None


def disclose(
    store: Any,
    cfg: Any,
    catalogs: Any,
    kind: str,
    *,
    side: str | None = None,
    record: tuple[str, str] | None = None,
    project: str | None = None,
    sensitivity: str | None = None,
    task: str | None = None,
) -> Disclosure:
    """The disclosure for a kind of work (`ask`, `conversation` or `hand_in`) on a side, in a project (which is on one
    side) or about a record, at the level of privacy the person gave what they hand in. For `task`, `task` names an
    add-on's kind of work, which is worked out the same way: the record it is about gives the side and the level."""
    view = store.read()
    own = kind == TASK
    if own:
        if not task or "/" not in task or task not in store.plugins.tasks:
            raise ValueError(f"no such kind of work: {task}")
        run_as = task
        about_record = record
    elif kind not in KINDS:
        raise ValueError(f"no such kind of work: {kind}")
    else:
        run_as = KINDS[kind]
        about_record = record if kind == "conversation" else None
    reads: frozenset[str] | None = None
    if (own or kind == "conversation") and record is not None and side is None:
        # The same rule the work itself is bound by, so what is said here is what it reads.
        reads = provenance.search_sides(store, cfg, {"task": run_as, "about": {"kind": record[0], "id": record[1]}})
        if reads is None:
            side = sides.side_of_record(view, cfg, record[0], record[1])
        elif len(reads) == 1:
            side = next(iter(reads))
    if side is None and project:
        side = sides.side_of_project(view, cfg, project)
    resolved = sides.resolve_side(view, cfg, side) if side else None
    name = sides.side_name_of(view, cfg, resolved) if resolved else None
    if resolved is None and reads is not None:  # on several sides, or on one that can't be told
        names = sides.side_names(view, cfg)
        name = ", ".join(names[s] for s in sides.side_ids(view, cfg) if s in reads and s in names)
        name = name or sides.word(cfg, "disclosure.off_every_side")
    many = len(sides.side_ids(view, cfg)) >= 2
    router = Router(cfg, store, env=os.environ)
    level = _level(store, run_as, about_record, sensitivity)
    # What is handed in lands on the side its project is on, or on the only side there is; that side's level raises it.
    lands = None
    if kind == "hand_in":
        lands = sides.side_of_project(view, cfg, project) if project else sides.only_side(view, cfg)
        if lands is not None and LEVELS.index(provenance.side_level(cfg, lands)) > LEVELS.index(level):
            level = provenance.side_level(cfg, lands)
    because, because_side = provenance.why_level(
        view, cfg, level, chosen=sensitivity, sides=[lands] if lands else (), about_record=about_record is not None
    )
    first = router.first_choice_for(run_as, level)
    account = path = state = None
    go = False
    if first is not None:
        account = first.provider
        path = of_account(cfg.ai.providers[first.provider]).path
        known = _price_known(cfg, store, catalogs, first.provider, first.model_key, first.model_id)
        state = pricing.state_of(cfg, first.provider, 0.0 if known else None)
        go = pricing.go_needed(cfg, state)
    return Disclosure(
        kind=kind,
        task=task if own else None,
        side=resolved,
        side_name=name,
        spans_every_side=resolved is None and many and reads is None,
        record=about_record,
        account=account,
        data_path=path,
        price_state=state,
        confirm_above_usd=cfg.ai.budgets.confirm_above_usd,
        go_needed=go,
        level=level,
        blocked=router.blocked_for(run_as, level) if first is None else (),
        history_results=cfg.steward.conversation.history_results if kind == "conversation" else 0,
        level_because=because,
        level_side_name=because_side,
    )
