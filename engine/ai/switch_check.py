"""The check that comes with a switch of a tier's account or model (design 6.16, 6.22).

Changing which account or model does a tier's work is exactly when learning and extraction can get worse without anyone
noticing, so the person is offered a check with the switch: a small fixed set of the evaluation's cases (`QUICK`), one
run each, on the new choice, with the estimate shown first. The whole set stays the skill test's
(`engine/ai/measure.py`). A pass keeps the switch. A finished check below the minimum is a line on Today with Switch
back, which restores what the tier had before, and Keep it. A check where little ran is unfinished: it is not that
line, and no failed score.

What is kept lives on this computer, in the workspace's private folder: for each switched tier, the choice before and
after, what Switch back writes, the amount the person agreed to and how the check went. Each finished case is kept as
it finishes, so a check cut off by a restart goes on where it was while the agreed amount isn't used up
(`interrupted`). Nothing here is a setting.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine.ai import pricing
from engine.ai.check_journal import Journal
from engine.config import Config, load_config
from engine.legacy_names import private_dir
from engine.state_file import changing, write_whole

STATE_FILE = "ai-switches.json"
CHECKING, PASSED, FAILED = "checking", "passed", "failed"
#: A check that did not run to a score: nothing for the person to switch back over.
SKIPPED = "skipped"
#: A switch made on its own after a passed check (a newer model of the tier's family), waiting for the person's Keep or
#: Switch back.
MOVED = "moved"
#: The most failed cases a Today line names.
NAMED = 5
#: The share of a check's runs that must have been made for it to say anything: with less, it is unfinished.
ENOUGH = 0.75
#: The cases and the pair a switch is checked on, one run each, chosen so that every kind of work the evaluation has
#: (something handed in, a watched source, a note of the person's own, a letter to fit, a draft, a picture, the weekly
#: look at who they deal with, a correction and what it teaches) and every skill it measures is asked for once.
QUICK = (
    "meeting-minutes-glossary-facts-and-one-question",
    "decision-goes-to-the-named-decider",
    "one-unknown-name-in-three-to-dos-is-one-question",
    "question-asked-of-me-facts-hold-it",
    "delivery-window",
    "hostile-standing-rule",
    "a-stated-rule-takes-the-place-of-the-rule-it-contradicts",
    "promise-089-quoted-earlier-avery",
    "own-edit-closes-action",
    "own-note-meeting-promise-is-the-promisers-to-do",
    "guess-fit-hands-the-letters-to-the-person-the-lesson-names",
    "action-work-drafts-the-message",
    "chat-picture-from-one-of-the-people-named-in-it",
    "weekly-look-proposes-people-from-the-tally",
    "acronym",
)


@dataclass(frozen=True)
class Switch:
    """A tier moving from one choice ("account/model") to another."""

    tier: str
    before: str
    after: str
    model: str | None = None  # the model `after` stands for, as "account/model id"


def path_of(store: Any) -> Path:
    """Where this workspace keeps the state of its switch checks."""
    return private_dir(store.path.parent) / STATE_FILE


def _model_id(cfg: Config, ref: str) -> str | None:
    name, _, short = ref.partition("/")
    provider = cfg.ai.providers.get(name)
    return provider.models.get(short, short) if provider is not None else None


def switches(before: Config, after: Config) -> list[Switch]:
    """The tiers that had an account and now do their work on another account or another model. A tier that had none
    isn't switching, it is being set up."""
    found = []
    for tier, now in after.ai.tiers.items():
        old = before.ai.tiers.get(tier)
        if old is None or not old.use or not now.use:
            continue
        if old.use != now.use or _model_id(before, old.use) != _model_id(after, now.use):
            found.append(Switch(tier, old.use, now.use, f"{now.use.partition('/')[0]}/{_model_id(after, now.use)}"))
    return found


# ---- what is kept ----------------------------------------------------------------------------------------------------


def read(store: Any) -> dict[str, dict[str, Any]]:
    """Every tier's kept entry: `state` (checking, passed or failed), `before` and `after`, `restore` (the settings
    Switch back writes: `changes` and `reset`), `failed` (what didn't pass, by name), `unfinished` and `at`."""
    import json

    try:
        data = json.loads(path_of(store).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (
        {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data, dict) else {}
    )


def _write(store: Any, data: dict[str, dict[str, Any]]) -> None:
    import json

    write_whole(path_of(store), json.dumps(data, sort_keys=True, indent=2) + "\n")


def restore_of(tier: str, saved_changes: list[dict[str, Any]]) -> dict[str, Any]:
    """What a tier had before a switch: the saved settings of the switch that belong to it (its own choice, the models
    of the accounts and their prices), each with the value it had before, or reset when it had none of its own. What
    Switch back writes from it is `back`."""
    changes: dict[str, Any] = {}
    reset: list[str] = []
    for change in saved_changes:
        key = change["key"]
        models = key.startswith("ai.providers.") and key.endswith(".models")
        if not (key.startswith((f"ai.tiers.{tier}.", "ai.prices.")) or models):
            continue
        if change.get("was_default"):
            reset.append(key)
        else:
            changes[key] = change["before"]
    return {"changes": changes, "reset": reset}


@dataclass(frozen=True)
class Back:
    """What Switch back writes: `changes` and `reset`, and the other kinds of work that go on using the name the
    switched one had (`shared`), which are left as they are."""

    changes: dict[str, Any]
    reset: list[str]
    shared: list[str]


def back(cfg: Config, tier: str, entry: Mapping[str, Any]) -> Back:
    """What puts one tier back as it was, over the settings as they are now: its own choice, and the one entry of its
    account's list of models it used, merged into the list as it is now. Nothing added or changed since is taken away.
    When another kind of work uses that entry by now, it keeps it, and the tier's earlier model gets a name of its
    own."""
    before = entry["restore"]
    own = f"ai.tiers.{tier}."
    changes = {k: v for k, v in before["changes"].items() if k.startswith(own)}
    reset = [k for k in before["reset"] if k.startswith(own)]
    account, _, short = str(entry["before"]).partition("/")
    key = f"ai.providers.{account}.models"
    earlier = (before["changes"].get(key) or {}).get(short)
    provider = cfg.ai.providers.get(account)
    if earlier is None or provider is None or provider.models.get(short) == earlier:
        return Back(changes, reset, [])
    models, ref = dict(provider.models), f"{account}/{short}"
    shared = [t for t, s in cfg.ai.tiers.items() if t != tier and short in models and ref in (s.use, *s.fallback)]
    name = short
    if shared:
        name = next((n for n, model in models.items() if model == earlier), "")
        if not name:
            plain = earlier.replace(".", "-")  # a name is part of a setting's own name, where a dot parts it
            name = next(n for n in (plain, *(f"{plain}-{i}" for i in range(2, 99))) if n not in models)
        changes[f"{own}use"] = f"{account}/{name}"
        reset = [k for k in reset if k != f"{own}use"]
    if models.get(name) != earlier:
        changes[key] = {**models, name: earlier}
        price = before["changes"].get(f"ai.prices.{ref}")
        if price is not None and "." not in name:  # it was given for this model, and went when the model did
            changes[f"ai.prices.{account}/{name}"] = price
    return Back(changes, reset, shared)


def begin(
    store: Any,
    found: list[Switch],
    saved_changes: list[dict[str, Any]],
    *,
    check: bool,
    agreed: Mapping[str, float | None] | None = None,
) -> None:
    """Keep each switch: to be checked now, or (without a check) just forgetting any earlier entry for its tier, which
    this switch supersedes; a check of the earlier one that still runs makes no further call. `agreed` is what the
    person agreed to spend on each tier's check, None when no price is known."""
    with changing(path_of(store)):
        data = read(store)
        for switch in found:
            earlier = data.pop(switch.tier, None)
            if earlier is not None:
                _journal_file(store, switch.tier, earlier).clear()
            if check:
                data[switch.tier] = {
                    "state": CHECKING,
                    "before": switch.before,
                    "after": switch.after,
                    "restore": restore_of(switch.tier, saved_changes),
                    "failed": [],
                    "unfinished": None,
                    "go": uuid.uuid4().hex,
                    "agreed_usd": (agreed or {}).get(switch.tier),
                    "model": switch.model,
                    "at": datetime.now(UTC).isoformat(),
                }
        _write(store, data)


def clear(store: Any, tier: str) -> dict[str, Any] | None:
    """Forget a tier's entry (Keep it, or Switch back); returns what was there."""
    with changing(path_of(store)):
        data = read(store)
        gone = data.pop(tier, None)
        if gone is not None:
            _write(store, data)
        return gone


def failed(store: Any) -> dict[str, dict[str, Any]]:
    """The tiers whose finished check found problems and that the person hasn't decided about. A check that did not
    finish is not one of them."""
    return {tier: entry for tier, entry in read(store).items() if entry.get("state") == FAILED}


def keep_moved(
    store: Any, switch: Switch, saved_changes: list[dict[str, Any]], usd_per_day: float | None = None
) -> None:
    """Keep a switch made on its own after its check passed: Switch back restores what the tier had, Keep clears it.
    Any earlier entry of the tier is superseded."""
    with changing(path_of(store)):
        data = read(store)
        data[switch.tier] = {
            "state": MOVED,
            "before": switch.before,
            "after": switch.after,
            "restore": restore_of(switch.tier, saved_changes),
            "failed": [],
            "unfinished": False,
            "usd_per_day": usd_per_day,
            "at": datetime.now(UTC).isoformat(),
        }
        _write(store, data)


def moved(store: Any) -> dict[str, dict[str, Any]]:
    """The tiers moved on their own that the person hasn't decided about."""
    return {tier: entry for tier, entry in read(store).items() if entry.get("state") == MOVED}


def _journal_file(store: Any, tier: str, entry: Mapping[str, Any], model: str = "") -> Journal:
    return Journal(private_dir(store.path.parent), f"switch:{tier}:{entry.get('go')}", model)


def journal(store: Any, cfg: Config, tier: str, entry: Mapping[str, Any]) -> Journal:
    """What the check of a tier's switch finished and spent so far: one record for each go the person gave, for the
    model that go was for."""
    ref = str(entry["after"])
    return _journal_file(store, tier, entry, entry.get("model") or f"{ref.partition('/')[0]}/{_model_id(cfg, ref)}")


def interrupted(store: Any, cfg: Config) -> None:
    """Settle the checks an earlier run of the app left, as a skill test's are (`engine.ai.measure.interrupted`): one
    that was running goes on where it was while what the person agreed to isn't used up; past that, or when an earlier
    version of the app left it, it is put aside as unfinished. Called when no thread is checking."""
    from engine.ai.measure import asks_again

    with changing(path_of(store)):
        data = read(store)
        left_over = {
            tier: entry
            for tier, entry in data.items()
            if entry.get("state") == CHECKING and (entry.get("started") or not {"agreed_usd", "model"} <= entry.keys())
        }
        for tier, entry in left_over.items():
            ref = str(entry["after"])
            why = asks_again(cfg, ref, entry, journal(store, cfg, tier, entry).spent_usd)
            if why is None:
                entry |= {"started": False, "resumed": True}
            else:
                entry |= {"state": SKIPPED, "failed": [], "unfinished": True, "why": why}
        if left_over:
            _write(store, data)


#: How many days a check that didn't finish is told beside the accounts.
TOLD_DAYS = 7


def progress(store: Any, cfg: Config) -> list[dict[str, Any]]:
    """The checks to tell about beside the accounts, by tier: those waiting or running, and those that stopped before
    the end, for some days while the tier still uses what was checked. Each with how many of its runs are finished,
    of how many, and what it spent (None for an account that costs nothing by the call, and for one whose cost isn't
    known, which `cost_unknown` says)."""
    from engine.ai.measure import cost_unknown

    found = []
    for tier, entry in read(store).items():
        state, ref, why = entry.get("state"), str(entry.get("after")), entry.get("why")
        told = state == SKIPPED and why and why != "not_allowed" and _days_since(entry.get("at")) <= TOLD_DAYS
        if not (state == CHECKING or told) or tier not in cfg.ai.tiers or cfg.ai.tiers[tier].use != ref:
            continue
        account = ref.partition("/")[0]
        kept = journal(store, cfg, tier, entry)
        unknown = cost_unknown(cfg, ref, kept, entry.get("agreed_usd"))
        found.append(
            {
                "tier": tier,
                "after": ref,
                "state": state,
                "why": why,
                "done": len(kept.results),
                "total": entry.get("total") or 0,
                "spent_usd": None if unknown or pricing.is_flat(cfg, account) else kept.spent_usd,
                "cost_unknown": unknown,
            }
        )
    return found


def _days_since(at: Any) -> float:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(str(at))).total_seconds() / 86400
    except (TypeError, ValueError):
        return float("inf")


def stop(store: Any, tier: str) -> bool:
    """Stop a tier's check at the person's word: it makes no further call, and the switch stays. Returns whether there
    was one."""
    from engine.ai.measure import STOPPED

    with changing(path_of(store)):
        data = read(store)
        entry = data.get(tier)
        if entry is None or entry.get("state") != CHECKING:
            return False
        entry |= {"state": SKIPPED, "failed": [], "unfinished": True, "why": STOPPED, "at": _now()}
        _write(store, data)
        return True


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _going(store: Any, tier: str, go: str | None) -> bool:
    """Whether a check that runs may make its next call: nobody stopped it, and no later switch took its place."""
    entry = read(store).get(tier)
    return entry is not None and entry.get("state") == CHECKING and entry.get("go") == go


def waiting(store: Any) -> list[str]:
    """The tiers whose check is still to run."""
    return [tier for tier, entry in read(store).items() if entry.get("state") == CHECKING]


# ---- the check -------------------------------------------------------------------------------------------------------


def _template() -> Path:
    """The folder the evaluator reads its cases, pairs, scenarios and starting records from."""
    from engine.shipped import evaluation

    return evaluation()


#: About how many calls one learning pair makes, for its estimate.
PAIR_CALLS = 3


def evaluate_on(
    account: str,
    cfg: Config,
    ws: Any,
    env: Mapping[str, str],
    most_private: str | None = None,
    ai_config: Path | None = None,
    meter: Any = None,
    journal: Journal | None = None,
    quick: bool = False,
) -> Any:
    """The report of the golden cases, the plugins' own cases and the learning pairs on one choice, with the person's
    accounts: what `thimbleby evaluate` and `thimbleby evaluate --pairs` run, as one report. With `quick`, the small
    fixed set, one run each (`QUICK`). Each finished run is added to the matrix as it finishes, and with `journal` it
    is kept too, and one already kept is not made or added again. With `most_private`, only the
    ones whose material is no more private than that run (measuring an account that may not see the rest). `ai_config`
    is the accounts file to run with (the saved one unless a change isn't saved yet). With `meter`, what the runs cost
    is counted in the person's spending and none is made once a limit is used up."""
    from engine.ai.matrix import record_report
    from engine.evaluate import Report, evaluate
    from engine.pairs import evaluate_pairs

    runs, only = (1, list(QUICK)) if quick else (cfg.ai.evaluation.runs, None)
    added = _Adding(ws, cfg, journal)
    cases = evaluate(
        _template(),
        account=account,
        runs=runs,
        ai_config=ai_config or ws.config_dir / "ai.yaml",
        packs_of=ws.root,
        env=env,
        most_private=most_private,
        meter=meter,
        **({"only": only} if quick else {}),
        journal=added,
    )
    pairs = evaluate_pairs(
        _template(),
        account=account,
        runs=runs,
        ai_config=ai_config or ws.config_dir / "ai.yaml",
        env=env,
        most_private=most_private,
        meter=meter,
        **({"only": only} if quick else {}),
        journal=added,
    )
    for kind, done in (("cases", cases), ("pairs", pairs)):
        rest = replace(done, results=[r for r in done.results if (kind, r.case, r.run) not in added.done])
        record_report(ws, rest, stale_days=cfg.ai.skills.stale_days)
    return Report(
        cases.account,
        runs,
        [*cases.results, *pairs.results],
        {**cases.program_versions, **pairs.program_versions},
    )


class _Adding:
    """Adds each finished run to the matrix, and keeps it in the check's journal when it has one, in the same step: a
    check cut off loses nothing it finished and adds nothing twice."""

    def __init__(self, ws: Any, cfg: Config, journal: Journal | None) -> None:
        self.ws, self.cfg, self.journal = ws, cfg, journal
        self.done: set[tuple[str, str, int]] = set()  # the runs the matrix already holds, by set, case and run

    def found(self, kind: str, case: Mapping[str, Any], n: int) -> Any | None:
        kept = self.journal.found(kind, case, n) if self.journal is not None else None
        if kept is not None:
            self.done.add((kind, case["id"], n))
        return kept

    def finished(self, kind: str, case: Mapping[str, Any], result: Any, versions: Mapping[str, str | None]) -> None:
        from engine.ai.matrix import record_report, skills_of
        from engine.evaluate import Report

        if result.not_run:
            return
        if self.journal is not None:
            self.journal.finished(kind, case, result, versions)
        template = _template()
        one = Report(
            "",
            1,
            [result],
            dict(versions),
            case_set=skills_of(template, kind, self.ws.root),
            kind=kind,
            template=template.name,
        )
        record_report(self.ws, one, stale_days=self.cfg.ai.skills.stale_days)
        self.done.add((kind, case["id"], result.run))


def titles(ws: Any) -> dict[str, str]:
    """What each case and pair is called, by id, for the Today line."""
    from engine.evaluate import case_titles
    from engine.pairs import load_pairs, load_scenarios

    found = case_titles(_template(), ws.root)
    for item in (*load_pairs(_template()), *load_scenarios(_template())):
        found[item["id"]] = item.get("title") or item["id"]
    return found


def estimate(
    cfg: Config,
    ws: Any,
    ref: str,
    env: Mapping[str, str] | None = None,
    ai_config: Path | None = None,
    most_private: str | None = None,
    quick: bool = False,
    journal: Journal | None = None,
) -> tuple[float | None, int]:
    """About what the check of one choice would cost in USD (None when its price isn't known), and its case count.
    With `quick`, the small fixed set a switch is checked on, one run each; else every case, as often as the settings
    say. The runs `journal` holds are finished, so they are counted as cases and cost nothing more.
    `ai_config` is the accounts file to price it with (the saved one unless the change isn't saved yet). With
    `most_private`, cases and pairs whose material is more private than that aren't counted."""
    from engine.evaluate import estimate_cases

    runs = 1 if quick else cfg.ai.evaluation.runs
    price, count = estimate_cases(
        _template(),
        account=ref,
        runs=runs,
        ai_config=ai_config or ws.config_dir / "ai.yaml",
        packs_of=ws.root,
        env=env,
        most_private=most_private,
        calibrated_by=ws,
        **({"only": list(QUICK)} if quick else {}),
    )
    # A pair or scenario makes about PAIR_CALLS calls (the learning run, the later input and what it proposes), each
    # priced at the cases' average.
    cases, paired = _items(ws, most_private, quick)
    if price is None or not count:
        return None, count + len(paired)
    each = price / count / runs
    left_over = [count * runs, len(paired) * runs]
    if journal is not None:
        left_over = [journal.missing("cases", cases, runs), journal.missing("pairs", paired, runs)]
    return each * (left_over[0] + PAIR_CALLS * left_over[1]), count + len(paired)


def _items(ws: Any, level: str | None, quick: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """What a check runs, of what an account at `level` may see (None: all of it): the cases with the plugins' own,
    and the pairs with the scenarios."""
    from engine.evaluate import load_cases, load_pack_cases
    from engine.pairs import load_pairs, load_scenarios
    from engine.skills import within_level

    template = _template()

    def runs(item: dict[str, Any]) -> bool:
        return within_level(item, level) and (not quick or item["id"] in QUICK)

    return (
        [c for c in (*load_cases(template), *load_pack_cases(ws.root)) if runs(c)],
        [p for p in (*load_pairs(template), *load_scenarios(template)) if runs(p) and not p.get("pending")],
    )


def _visible(ws: Any, level: str | None, quick: bool = False) -> int:
    """How many cases, plugin cases, pairs and scenarios an account at `level` may see. None sees none."""
    return 0 if level is None else sum(len(found) for found in _items(ws, level, quick))


def enough(report: Any) -> bool:
    """Whether enough of a check's runs were made for its results to say anything about the model."""
    made = sum(not r.not_run for r in report.results)
    return bool(made) and made >= ENOUGH * len(report.results)


def judge(ws: Any, cfg: Config, report: Any) -> dict[str, Any]:
    """The verdict on a report of a check: passed when the score reaches the configured one, failed with the names of
    the cases that didn't come out right, or skipped when little or nothing could run (`enough`). A skip is not a
    failed score."""
    called = titles(ws)
    ran = [r for r in report.results if not r.not_run]
    if getattr(report, "stopped_by", None):
        # A spending limit cut the check short: what ran is no verdict, so it is never a pass and not a failed score.
        return {"state": SKIPPED, "failed": [], "unfinished": True, "why": report.stopped_by}
    names = [called.get(c, c) for c in report.cases() if any(not r.passed for r in ran if r.case == c)]
    if not enough(report):
        return {"state": SKIPPED, "failed": [], "unfinished": True}
    if report.pass_rate() >= cfg.ai.evaluation.min_score:
        return {"state": PASSED, "failed": [], "unfinished": False}
    return {"state": FAILED, "failed": names, "unfinished": False}


def run_waiting(
    ws: Any,
    store: Any,
    env: Mapping[str, str] | None = None,
    evaluator: Callable[[str, Config, Any, Mapping[str, str]], Any] | None = None,
) -> list[str]:
    """Run every check still waiting and keep its verdict. A check that passes the configured score keeps the switch
    and leaves nothing for the person. One that finishes below the minimum is kept as failed for Today. One that
    cannot run, including one whose account can see none of the cases, is kept as skipped and is not a failed score.
    Returns the tiers that were checked."""
    env = os.environ if env is None else env
    run = evaluator or evaluate_on
    done = []
    for tier in waiting(store):
        entry = read(store).get(tier)
        if entry is None or entry.get("state") != CHECKING:
            continue
        go = entry.get("go")
        kept: Journal | None = None
        try:
            cfg = load_config(ws.config_dir, env=dict(env))
            from engine.ai.measure import metered, most_private, settings_now, takes

            account = str(entry["after"]).partition("/")[0]
            level = most_private(cfg, account)
            total = _visible(ws, level, quick=True)
            with changing(path_of(store)):
                data = read(store)
                if tier in data:
                    data[tier] |= {"started": True, "total": total}
                    _write(store, data)
            if total == 0:
                # The same ceiling as the work. Nothing it may see is not a score, and nothing is sent.
                verdict = {"state": SKIPPED, "failed": [], "unfinished": True, "why": "not_allowed"}
            else:
                kept = journal(store, cfg, tier, entry)
                # A check spends the person's own money, so it counts toward their limits like any run.
                wrapped = metered(
                    run,
                    store,
                    cfg,
                    journal=kept,
                    stop_asked=lambda tier=tier, go=go: not _going(store, tier, go),
                    ceiling=entry.get("agreed_usd") if entry.get("resumed") else None,
                    settings=settings_now(ws, env),
                    ref=str(entry["after"]),
                    model=entry.get("model"),
                )
                how = {"most_private": level, "journal": kept, "quick": True}
                report = wrapped(entry["after"], cfg, ws, env, **{k: v for k, v in how.items() if takes(run, k)})
                verdict = judge(ws, cfg, report)
        except Exception:  # a check that can't run is not a pass and not a failed score
            verdict = {"state": SKIPPED, "failed": [], "unfinished": True}
        with changing(path_of(store)):
            data = read(store)
            current = data.get(tier)
            # The person may have switched again, stopped it, or decided, while the check ran: only its own entry takes
            # the verdict.
            if current is not None and current.get("go") == go and current.get("state") == CHECKING:
                data[tier] = {**current, **verdict, "started": False, "at": _now()}
                _write(store, data)
                if kept is not None and not verdict["unfinished"]:
                    kept.clear()  # it finished: nothing is left to go on with
        done.append(tier)
    return done
