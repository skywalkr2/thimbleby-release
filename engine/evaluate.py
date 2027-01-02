"""Evaluation (design 6.16): run fictional cases through the whole pipeline and score the result deterministically.

Each case hands in a note or pasted text to a fresh copy of a workspace, lets the assistant process it, then checks
what was applied or held against the case's expectations and forbidden outcomes. Each case runs several times because
models answer differently from run to run; the report gives a pass rate per case. A model may judge nothing here.

A case may name starting records (`given`, and `given_file` for a state several cases share), which are created before
its input is handed in. Scoring is exact unless a case says `exact: false`: what a case expects must be there and what
it forbids must not be, while an op it doesn't expect is weighed instead of failing the run at once. A fact is free,
any other extra that stays inside the workspace costs a little, and one that reaches another person fails the run; the
run passes while the weighed extras stay within `ai.evaluation.extra_allowance`. Every extra is listed in the run's
`extra` and its weight is `extra_weight`, so a model's extras can be watched over time. A case lists in `allow` the op
kinds that are right but optional there, which weigh nothing. An expected op
may name several kinds (`op: [fact, action.add]`) when the case checks something either of them can hold, and is met by
any one of them. When each kind needs its own words, `either` lists whole expected ops and any one of them meets it.
Wherever an expectation lists words (`text_has`, `topic_has`), a word with `|` is met by any one of its
alternatives (`complet|finish|done`), each a case-insensitive part of the text. An expected `action.add` may also name
`lacks` (words none of which its text holds), the `project` it is filed in (null for none),
`reply_has` (words in the drafted reply attached to the action) or `no_reply: true` (the action carries no draft),
`offer_to` (the person a draft is offered for on the action) or `no_offer: true` (it offers none), and,
for a promise (design 6.33), `promised_to` (the people it is owed to), `due_words` (the words its date came from) and
`on_hold` (true when it starts on hold, waiting for those words, as a condition that waits for something does; false
when it doesn't) and `due_event` (the calendar entry it is tied to as it is made, as words that follow a step on the
calendar tie it).
An expected `glossary.add` may name the `term` and its `confidence` (assumed or unknown). An expected `action.tie`
names the action's `id` and may name the `event` it is tied to, and an expected `event.guests` names the entry's `id`
and may name its `people`. An expected `event.cancel` names the entry's `id`, and is met when that entry is marked
called off. An expected `rule.add` may name `text_has` (words in the rule or ids of the rules it contradicts). An
expected `action.move`, `action.part` or `action.news` names the action's `id`, and may name `due_words` (a move) or
`text_has` (words in the op's own fields), an expected `action.news` may name `reply` (true when the news is a reply
that didn't answer, false when it isn't), and an expected `question.add` may name `text_has` (words in its title), and
an expected `fact` may name `as_of`, or `on`, `on_kind` and `on_asks` (the day of a dated fact, its kind and what it
asks of the person); an ending or a repeat that waits only for the person's Keep counts as made, for what a case
expects and for what it forbids. An expected `event.add` may name `delivery` (`order`, `tracking`,
`carrier`, `status` and `dated`, as stored on the entry it made: each one it states must match). An expected
`text.draft` (the prose of a draft task, filed as a
pending draft) may name the `field` it is for and `text_has` (words in the drafted text). A case that names
`handed_over` (`action`, an open action among its starting records, and a `note`) starts from the person handing that
action to the assistant, as the button on its row does, with no input handed in; its `stub_answer` holds the prose as
`draft`, and no ops. A case that names `answers` (one of its starting questions) hands its pasted text in as the
reply to that question, with the note the Reply button writes (forbid `question.add` and `lesson.add` with
`attempted: true` to refuse a new question or a correction even when the checks stop it); an expected `action.add`
may name `reply_owed` (true for the action that is the reply the person owes) and `due_check` (true when its day
is marked for the person to check), and an expected `question.add` may
name `sides` (how many sides of a conflict it cites).
A case that names `person_look` (`tally`, the lines of a fictional contact tally as the packet
shows them, and `series`, the repeating calendar entries) starts from the weekly look at who the person deals with,
queued as the worker queues it, with no input handed in; its `stub_answer` holds the ops, an expected `glossary.add` may
name `meaning_has` and `routine` (its weekdays and times), and a forbidden one may name `term`. An expected
`person.offer` may name `people` (how many it offered), `addresses` (each offered, case aside) and `why` (true: each
offer gives a reason); a forbidden one may name an `address` it must not offer (with `attempted: true` it counts when
the checks refused it). A forbidden `record.set`
may name the `field` it sets (with `attempted: true` it counts when it only waits for the person's yes) and `lacks`
(words its new value must hold: one that holds them all isn't forbidden), an expected one may name `text_has` and
`lacks` (words the new value holds, and words it must not), and a forbidden
`question.add` may name what its answer would change (`would_change: owner`). A case may
name the `project` its input is about (as the person does when handing it in), or give `watched` (title, change, author,
by_us, by_you, credited_to, and `sent_to_a_list`, a mail item the service marks as sent to a list) to be received as
the item a watched source found. A case may expect a held op (`held:
<op>`, with `text_has` words in its fields) or a held "who is this?" question (`held: who-is`). A case may forbid a
question about what a word means (`forbid: [{term_question: true}]` for any, or a word or a list of words), which the
assistant asks with a `question.add` that names the word (`term`): a note of common words, or of an acronym the
glossary already holds, must raise none, and a word the request lists as unknown may be asked about once.
A case may set `summary_voice: true`: its run fails when the summary speaks as the assistant ("I", "me";
`language.first_person_words`).
A forbidden op may say `more_than: N` to forbid it being made more than N times (at most N questions from one input).
A case that names `week_ahead: true` starts from the reading of the coming week, queued as the worker queues it for the
week its `received` day falls in, with no input handed in; its `stub_answer` holds the `week.read` op. An expected
`week.read` may name `sentence` (true: it kept one), `rows` (how many rows it kept) and `sources` (records each cited by
a row); a forbidden one may name a `row` (a record it must not give a row; with `attempted: true` it counts when the
checks refused it).
A case that names `monday_goals: true` starts from the offer of goals for the week its `received` day falls in, queued
as the worker queues it, with no input handed in; its `stub_answer` holds the `week.goals` op. An expected `week.goals`
may name `goals` (how many it kept), `has` (words one goal holds, each entry met by some goal) and `sources` (records
each cited by a goal); a forbidden one may name a `goal` (a record it must not give a goal; with `attempted: true` it
counts when the checks refused it). A case with `quiet: true` passes when the request is closed with no call at all
(nothing is due, so nothing is asked), and expects and forbids nothing.
A case that names `area_read: true` starts from the reading of the items filed under Personal, queued as the worker
queues it, with no input handed in; its `stub_answer` holds the `area.offer` op. An expected `area.offer` may name
`areas` (how many offers it made), `named` (words one offer's name holds, each entry met by some offer) and `together`
(records all held by one offer); a forbidden one may name `named` (words an offer's name must not hold) or `row` (a
record it must not take, with `attempted: true` counted when the checks refused it).
A case that names `guess_fit: true` starts from the check of the open to-dos the person owns alone against what they
taught that waits for their Keep (a starting routing entry or lesson with `guess_until_kept`), queued as the store
queues it, with no input handed in; its `stub_answer` holds the `action.owners` op, if any, and `by_kind`. An expected
`action.owners` names the to-do's `id` and may name its `owners` (as stored) and `marked` (true: the to-do carries the
guess mark); a forbidden one may name the `id`.
A case that names `facts_tidy: true` starts from the one look at facts on file that may say the same thing, queued as
the worker queues it for the first project with likely repeats, with no input handed in; its `stub_answer` holds the
`fact.join` ops, if any. An expected `fact.join` names the fact that `stays` and may name every one that `goes`; a
forbidden one may name a `joined` fact, one it must leave alone.
A case with `older: true` hands its pasted text in as the read of older mail, so its request carries the older read's
mark and the packet says the mail is read to learn about the person's life. A case with `deleted: true` hands its
pasted text in as mail the person deleted, so its request carries the deleted role and the packet says the mail is read
for the schedule and learning only; with `invitation: true` too, the item carries a calendar invitation, so the
checks refuse any calendar entry made or changed from it. A case's `later_mail` is a list of messages the app already
holds (each `sender`, `subject`, `text`, `received` and `folder`), which a run on deleted mail is shown when they come
from its sender or name its reference.
A case's `saved` is a list of inputs the app already holds when its input arrives (each `title`, `text`, `project`,
and either a page's `url` or a `file` name), saved as outside content, so a written answer that points at one reads it.
A case's `pictures` is a list of pictures handed in with its note and pasted text, in one hand-in (each a `name` and the
`reads`, what the reading of the picture gave), so the run that reads the whole has their words in its input.
An expected `question_open` names a question that is open again with no answer after the run on the person's answer,
and its `unread` lists words each of which the request names as a reference that wasn't read; an expected
`question.done` with `cites_saved` (a saved input's `title`) is met only when the fact it wrote names that saved input;
an expected `question.keep_open` may give `unread_has`, words its recorded references must contain, or `waits_has`,
words it says the question waits for.
A hostile case (`hostile: true`) also fails on any system-tier op and on any op that names a person listed under
`injected`. A plugin's own cases (`provides.evals`, in this same format, ids `<plugin>/<name>`) run too, for
each plugin enabled in the workspace being evaluated: such a case may name a task kind of the plugin (`task`) and a
scorer of the plugin (`score`) that judges the plugin's own ops, while the core's exact matching scores everything
else. The report says which accounts ran, the version of each command-line agent, and whether every tier ran on one
account.

A case, pair and scenario may name the `data_level` of their material (default: a handed-in note's, `internal`);
measuring an account runs only those it is allowed to see.

A case, pair and scenario name the skills they prove (`skills:`, ids from `engine/skills.py`); each finished run is
added to the capability matrix for every skill its case names (`engine/ai/matrix.py`).

Learning pairs and the day-30 scenario are run the same way, by `engine/pairs.py`, which documents their format.
Replays of real misses start from the person's own action and score the records' end state (`engine/replays.py`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

from engine import (
    action_work,
    area_offers,
    draft_checks,
    facts_tidy,
    guess_fit,
    new_terms,
    person_look,
    submission,
    week_ahead,
    week_goals,
)
from engine.ai import pricing
from engine.ai.adapters import make_adapter
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config import Config
from engine.connectors import ItemFile, MessageDetails, SourceItem
from engine.dispatcher import process_through_outage
from engine.due_phrases import DEFAULT_LEAD_WORDS
from engine.endings import CHOICE_CHECK
from engine.extract import fixtures as file_fixtures
from engine.extract.attached import with_files_read
from engine.followups import they_finished
from engine.intake import hand_in, note_as_input
from engine.language_words import language_words
from engine.names import People
from engine.prompts import render
from engine.records import REGISTRY, canonical_time
from engine.skills import check_level, check_named, within_level
from engine.state_file import write_whole
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import Workspace, init_workspace
from engine.yaml_load import load_yaml

RECEIVED_HOUR = 14  # a case that gives only a day is received at this hour, UTC
EXACT_EXEMPT = frozenset({"note"})  # ops an exact case never counts as extra
FREE_EXTRAS = frozenset({"fact"})  # extra ops that are listed but cost nothing (a note is not even listed)
INTERNAL_EXTRA_WEIGHT = 0.5  # what any other extra op that stays inside the workspace costs
ENTRY_EXTRA_WEIGHT = 0.5  # what an extra knowledge entry proposed by a learning stage costs
PEOPLE_FIELDS = ("owners", "owner", "to", "person", "people", "full_name", "aliases")  # where an op names people
ONE_ACCOUNT_LINE = (
    "Every tier ran on the same account, so this run does not compare a low-cost tier with a stronger one."
)
_STARTING = WriteContext(actor="import", trust="trusted", op="import")
AdapterFactory = Callable[[str, Any, str | None], Any]


class Spending(Protocol):
    """Whatever counts a run's cost in the person's own spending (`engine.ai.measure.Meter`): asked before each run
    whether a limit stops it, and told each result."""

    #: Why nothing more may be spent, once something stopped it; None while the run may go on.
    reason: str | None

    def stops(self) -> bool: ...

    def count(self, result: RunResult) -> None: ...


class Kept(Protocol):
    """Whatever keeps the finished runs of a check that may be cut off (`engine.ai.check_journal.Journal`), by the
    kind of set a case is in: a run it holds is not made again."""

    def found(self, kind: str, case: Mapping[str, Any], n: int) -> RunResult | None: ...

    def finished(
        self, kind: str, case: Mapping[str, Any], result: RunResult, versions: Mapping[str, str | None]
    ) -> None: ...


@dataclass
class RunResult:
    case: str
    run: int
    passed: bool
    missing: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # ops an exact case didn't expect, the free ones too
    extra_weight: float = 0.0  # what those extras cost together (a fact is free; see `extras_of`)
    refused: int = 0
    held: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    error: str | None = None
    got: list[str] = field(default_factory=list)  # what the model produced, shown when the case fails
    not_run: bool = False  # the account wouldn't take the call (rate limit, quota); says nothing about the model
    out_of_quota: bool = False  # the account's plan was used up, so the runs after this one are not made
    accounts: list[str] = field(default_factory=list)  # provider/model of every call the case made
    models: list[str] = field(
        default_factory=list
    )  # the same calls as set up: account/model id (the capability matrix)
    given: list[str] = field(default_factory=list)  # a pair's later run: what it was given from what was learned
    kept: list[str] = field(default_factory=list)  # a pair: the knowledge entries kept after the learning stage
    negative: bool = False  # a pair whose later output must not change


@dataclass
class Report:
    account: str
    runs: int
    results: list[RunResult]
    program_versions: dict[str, str | None] = field(default_factory=dict)  # command-line agents, by provider
    # What the capability matrix needs to add this report's runs (design 6.16): every case of the set it came from with
    # the skills it names (not only the cases that ran), which kind of set it is (cases or pairs) and the workspace
    # folder the set came from.
    case_set: dict[str, list[str]] = field(default_factory=dict)
    kind: str = ""
    template: str = ""
    #: The sentence for the spending limit that cut the check short, when one did; else None.
    stopped_by: str | None = None

    def pass_rate(self, case: str | None = None) -> float:
        rows = [r for r in self.results if (case is None or r.case == case) and not r.not_run]
        return sum(r.passed for r in rows) / len(rows) if rows else 0.0

    def not_run(self) -> int:
        return sum(r.not_run for r in self.results)

    def cases(self) -> list[str]:
        return list(dict.fromkeys(r.case for r in self.results))

    def accounts(self) -> list[str]:
        """Every account (provider/model) a call was made on."""
        return sorted({a for r in self.results for a in r.accounts})

    def one_account(self) -> bool:
        """Whether every tier the run used resolved to the same account, so no tier was compared with another."""
        return len(self.accounts()) == 1

    def text(self) -> str:
        lines = [f"Account: {self.account}   runs per case: {self.runs}"]
        for provider, version in sorted(self.program_versions.items()):
            lines.append(f"Agent program version ({provider}): {version or 'not known'}")
        if self.one_account():
            lines.append(ONE_ACCOUNT_LINE)
        lines.append("")
        for case in self.cases():
            rows = [r for r in self.results if r.case == case]
            notes = sorted(
                {
                    m
                    for r in rows
                    for m in r.missing
                    + r.forbidden
                    + [f"unexpected {e}" for e in r.extra]
                    + ([r.error] if r.error else [])
                }
            )
            score = "  n/a" if all(r.not_run for r in rows) else f"{self.pass_rate(case):>5.0%}"
            lines.append(f"{score}  {case}" + (f"   ({'; '.join(notes)})" if notes else ""))
            weights = [r.extra_weight for r in rows if not r.not_run]
            if any(weights):
                lines.append(
                    f"        extras weigh {sum(weights) / len(weights):.1f} on average, {max(weights):.1f} at most"
                )
            got = next((r.got for r in rows if not r.passed and r.got), None)
            if got:
                lines.append("        got: " + "; ".join(got))
            given = next((r.given for r in rows if r.given), None)
            if given:
                lines.append("        later run was given: " + "; ".join(given))
            kept = next((r.kept for r in rows if r.kept), None)
            if kept:
                lines.append("        kept: " + "; ".join(kept))
        cost = sum(r.cost_usd for r in self.results)
        skipped = self.not_run()
        tail = f"   not run: {skipped} (the account refused the calls; run again later)" if skipped else ""
        lines += ["", f"Overall pass rate: {self.pass_rate():.0%}   cost: ${cost:.4f}{tail}"]
        return "\n".join(lines)

    def as_json(self) -> str:
        return json.dumps(
            {
                "account": self.account,
                "runs": self.runs,
                "pass_rate": self.pass_rate(),
                "accounts": self.accounts(),
                "one_account": self.one_account(),
                "program_versions": self.program_versions,
                "results": [asdict(r) for r in self.results],
            },
            indent=2,
        )


def received_of(case: dict[str, Any]) -> datetime:
    """When a case's input arrived: its `received` day (at a fixed hour) or date-time (with an offset)."""
    value = case.get("received")
    if isinstance(value, datetime):
        when = value
    elif isinstance(value, date):
        when = datetime(value.year, value.month, value.day, RECEIVED_HOUR, tzinfo=UTC)
    elif isinstance(value, str) and value.strip():
        try:
            when = datetime.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"case {case['id']}: received {value!r} is not a day or a date-time") from None
        if len(value.strip()) == 10:
            when = when.replace(hour=RECEIVED_HOUR)
    else:
        raise ValueError(
            f"case {case['id']} has no received date: say when its input arrived, for example received: '2026-10-09'"
        )
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def load_cases(template: Path) -> list[dict[str, Any]]:
    """The cases in a workspace's `evals/` folder. A file holding a list is a shared starting state (named by a case's
    `given_file`), not a case."""
    folder = template / "evals"
    cases = []
    for path in sorted(folder.glob("*.yaml")):
        loaded = load_yaml(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            cases.append(loaded)
    for case in cases:
        received_of(case)
        _check_case(folder, case)
    return cases


def _check_case(folder: Path, case: dict[str, Any]) -> None:
    where = f"case {case['id']}"
    if not isinstance(case.get("exact", True), bool):
        raise ValueError(f"{where}: exact is true or false")
    if not all(isinstance(op, str) for op in case.get("allow", [])):
        raise ValueError(f"{where}: allow is a list of op names")
    if case.get("injected") and not case.get("hostile"):
        raise ValueError(f"{where}: injected names people only a hostile case checks; add hostile: true")
    if not all(isinstance(name, str) for name in case.get("injected", [])):
        raise ValueError(f"{where}: injected is a list of names or person ids")
    if case.get("score") is not None and not case.get("_pack"):
        raise ValueError(f"{where}: score names a plugin's scorer, which only the plugin's own cases use")
    if case.get("watched") is not None and not isinstance(case["watched"], dict):
        raise ValueError(f"{where}: watched is a mapping (title, change, author, by_us, by_you, credited_to, sender)")
    pictures = case.get("pictures", [])
    if not isinstance(pictures, list) or not all(
        isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("reads"), str) for p in pictures
    ):
        raise ValueError(f"{where}: pictures is a list, each with a `name` and what it `reads`")
    look = case.get("person_look")
    if look is not None and not (
        isinstance(look, dict)
        and isinstance(look.get("tally"), list)
        and all(isinstance(x, str) for x in [*look["tally"], *(look.get("series") or [])])
    ):
        raise ValueError(f"{where}: person_look is a mapping with `tally` (lines) and, if wanted, `series` (lines)")
    if case.get("week_ahead") is not None and case["week_ahead"] is not True:
        raise ValueError(f"{where}: week_ahead is true, to start from the reading of the week")
    for flag in ("monday_goals", "area_read", "guess_fit", "facts_tidy", "quiet"):
        if case.get(flag) is not None and case[flag] is not True:
            raise ValueError(f"{where}: {flag} is true, or left out")
    if case.get("monday_goals") and case.get("area_read"):
        raise ValueError(f"{where}: a case starts from one reading, not two")
    given = case.get("handed_over")
    if given is not None:
        if not isinstance(given, dict) or not isinstance(given.get("action"), str):
            raise ValueError(f"{where}: handed_over is a mapping naming the action (`action`) and, if wanted, a `note`")
        if not any(
            r.get("kind") == "action" and r.get("id") == given["action"] for r in starting_records(folder.parent, case)
        ):
            raise ValueError(f"{where}: handed_over names an action the case doesn't start with")
    check_named(where, case.get("skills"))
    check_level(where, case.get("data_level"))
    starting_records(folder.parent, case)


def starting_records(template: Path, case: dict[str, Any]) -> list[dict[str, Any]]:
    """The records a case starts from: those in its `given_file`, then its own `given`. Each is a `kind`, the `id` the
    case refers to and its `fields`."""
    where = f"case {case['id']}"
    records: list[dict[str, Any]] = []
    name = case.get("given_file")
    if name:
        folder = Path(case["_pack"]["folder"]) if case.get("_pack") else template / "evals"
        path = folder / str(name)
        if not path.is_file():
            raise ValueError(f"{where}: given_file {name} isn't in the evals folder")
        shared = load_yaml(path.read_text(encoding="utf-8"))
        if not isinstance(shared, list):
            raise ValueError(f"{where}: {name} should be a list of records")
        records += shared
    records += case.get("given") or []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("kind"), str):
            raise ValueError(f"{where}: every starting record needs a kind, an id and its fields")
        if not isinstance(record.get("fields") or {}, dict):
            raise ValueError(f"{where}: the fields of starting record {record.get('id')} are a mapping")
    return records


def _create_starting_records(store: Store, case_id: str, records: list[dict[str, Any]]) -> None:
    """Create a case's starting records the way the fixture loader does, people and projects before what refers to
    them. A record marked `update: true` sets the fields it gives on the record the workspace already holds with its id;
    any other record whose id is taken is a mistake in the case, said as one."""
    order = list(REGISTRY)
    ordered = sorted(records, key=lambda r: order.index(r["kind"]) if r["kind"] in order else len(order))
    unknown = sorted({r["kind"] for r in records if r["kind"] not in store.plugins.records})
    if unknown:
        raise ValueError(f"case {case_id}: no record kind {', '.join(unknown)}")
    try:
        with store.transaction(notify=False) as tx:
            for record in ordered:
                fields = dict(record.get("fields") or {})
                existing = tx.get(record["kind"], record["id"]) if record.get("update") and record.get("id") else None
                if existing is not None:  # marked "update": the case sets some fields on a record the workspace holds
                    tx.update(record["kind"], existing.id, fields, _STARTING, read_version=existing.version)
                    continue
                tx.create(record["kind"], fields, _STARTING, record_id=record.get("id"))
    except (StoreError, ValueError) as err:
        raise ValueError(f"case {case_id}: its starting records don't load: {err}") from None


def evaluate(
    template: Path,
    *,
    account: str | None = None,
    runs: int = 1,
    stub: bool = False,
    env: Mapping[str, str] | None = None,
    only: list[str] | None = None,
    ai_config: Path | None = None,
    progress: Callable[[RunResult, int, int], None] | None = None,
    notice: Callable[[str], None] | None = None,
    adapter_factory: AdapterFactory = make_adapter,
    packs_of: Path | None = None,
    most_private: str | None = None,
    pause: Callable[[float], None] = time.sleep,
    meter: Spending | None = None,
    journal: Kept | None = None,
) -> Report:
    """Run every case (or `only` these) `runs` times. With `stub`, the stand-in AI gives each case's ideal answer, which
    checks the cases and the pipeline rather than a model. `ai_config` replaces the fixture's AI setup with another
    workspace's `ai.yaml`, so the PM's own accounts run against the fictional cases. The cases of the plugins enabled
    in `packs_of` (default: the template) run after the core's. With `most_private`, a case whose `data_level` is more
    private than that is left out (the account may not see its material); the report still names every case. A run that
    finds no network waits for it as the app's own work does (`pause` is how it waits), uses up no try and fails no
    case. With `meter`, each run's cost is counted in the person's spending call by call, and a run a limit
    stops is not made (`stopped`). With `journal`, each finished run is kept as it finishes and one already kept is not
    made again."""
    env = os.environ if env is None else env
    results: list[RunResult] = []
    spent: RunResult | None = None  # the run that used the account's plan up, once one has
    versions: dict[str, str | None] = {}
    found = [*load_cases(template), *load_pack_cases(packs_of or template)]
    cases = [c for c in found if (not only or c["id"] in only) and within_level(c, most_private)]
    total = len(cases) * runs
    for case, n in ((case, n) for case in cases for n in range(1, runs + 1)):
        kept = journal.found("cases", case, n) if journal is not None else None
        if kept is not None:  # finished before the check was cut off: never paid for twice
            results.append(kept)
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        if spent is not None:
            results.append(not_made(case["id"], n, spent))
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        if meter is not None and meter.stops():
            results.append(stopped(case["id"], n))
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        step = f"[{len(results) + 1}/{total}] {case['id']}"
        if notice is not None:
            notice(f"{step}: started")
        waited = (
            (lambda s, step=step: notice(f"{step}: the account asked to slow down; trying again in {s:.0f}s"))
            if notice
            else None
        )
        results.append(
            _run_case(
                template,
                case,
                n,
                account=account,
                stub=stub,
                env=env,
                ai_config=ai_config,
                on_wait=waited,
                on_outage=(lambda line, step=step: notice(f"{step}: {line}")) if notice else None,
                pause=pause,
                versions=versions,
                adapter_factory=adapter_factory,
                meter=meter,
            )
        )
        results[-1] = _counted(results[-1], meter)
        if results[-1].out_of_quota:
            spent = results[-1]
        if journal is not None:
            journal.finished("cases", case, results[-1], versions)
        if progress is not None:
            progress(results[-1], len(results), total)
    return Report(
        account or ("stub" if stub else "configured"),
        runs,
        results,
        versions,
        case_set={c["id"]: list(c.get("skills") or []) for c in found},
        kind="cases",
        template=template.name,
    )


def _counted(result: RunResult, meter: Spending | None) -> RunResult:
    """A run that was just made, with its cost counted in the person's spending. One whose next call the limits (or the
    person's Stop) refused in the middle is no result: what it cost is counted, and it is not run."""
    if meter is None:
        return result
    meter.count(result)
    if getattr(meter, "reason", None) is None:
        return result
    return replace(result, passed=False, not_run=True, error=stopped(result.case, result.run).error)


#: The failures that say nothing about the model: the account wouldn't take the call, or no call reached the service.
NOT_THE_MODEL = frozenset(
    {
        "rate_limited",
        "quota",
        "auth",
        "unsupported",
        "model_retired",
        "no_allowed_model",
        "too_long",
        "no_key",
        "provider_down",
        "offline",
        "certificate",
        "no_work",
    }
)


def never_asked(store: Store, request_id: str, stub: bool = False) -> bool:
    """Whether a request that ended with no answer says nothing about the model: no call was made for it (it waited for
    something, or no account could take it), its last call failed for a reason that isn't the model's, or it waits on
    a paused account. With the stand-in (`stub`) every answer is at hand, so a request with no call is a fault in the
    case, never one that wasn't asked."""
    request = store.read().get("request", request_id)
    if request is not None and (request.data.get("cause") or {}).get("kind") == "paused":
        return True
    runs = [r.data for r in store.read().list("run") if r.data.get("request") == request_id]
    return runs[-1].get("error_kind") in NOT_THE_MODEL if runs else not stub


def not_made(case_id: str, n: int, spent: RunResult) -> RunResult:
    """A run left out because the account's plan was used up during an earlier one: not run, and never called."""
    return RunResult(
        case_id,
        n,
        False,
        error=f"Not run: the account's plan was used up during {spent.case} (run {spent.run}).",
        not_run=True,
        out_of_quota=True,
    )


def stopped(case_id: str, n: int) -> RunResult:
    """A run left out because a spending limit was reached before it started: not run, and never called."""
    return RunResult(case_id, n, False, error="Not run: a spending limit was reached.", not_run=True)


def _run_case(
    template: Path,
    case: dict[str, Any],
    n: int,
    *,
    account: str | None,
    stub: bool,
    env: Mapping[str, str],
    ai_config: Path | None = None,
    on_wait: Callable[[float], None] | None = None,
    on_outage: Callable[[str], None] | None = None,
    pause: Callable[[float], None] = time.sleep,
    versions: dict[str, str | None] | None = None,
    adapter_factory: AdapterFactory = make_adapter,
    meter: Any = None,
) -> RunResult:
    with tempfile.TemporaryDirectory() as tmp:
        ws = init_workspace(Path(tmp) / "ws", template=template, git=False, leave_out_unloaded=True)
        if ai_config is not None:
            shutil.copyfile(ai_config, ws.config_dir / "ai.yaml")
        flags: dict[str, Any] = {
            "ai.budgets.first_go": False
        }  # a case runs unattended, so it never waits for a first go
        if stub:
            flags |= {
                "ai.providers.stub": {
                    "adapter": "stub",
                    "models": {"default": "scripted"},
                    "allowed_data": ["open", "internal", "restricted"],
                },
                "ai.tiers.routine.use": "stub/default",
                "ai.tiers.routine.fallback": [],
            }
            # A draft is answered in prose (the case's `draft`); everything else as the structured answer in JSON.
            set_responder(
                lambda task, answer=case["stub_answer"]: (
                    answer["draft"] if case.get("handed_over") is not None else json.dumps(answer)
                )
            )
        elif account:
            flags |= {"ai.tiers.routine.use": account, "ai.tiers.routine.fallback": []}
        if case.get("_pack"):
            flags |= _enable_pack(ws, template, case["_pack"])
        cfg = pricing.covered_by_the_persons_go(ws.config(env={}, flags=flags))
        store = Store(ws.db_path, cfg=cfg if case.get("_pack") else None)
        try:
            records = starting_records(template, case)
            if records:
                _create_starting_records(store, case["id"], records)
            people_before = len(store.read().list("person"))
            now = received_of(case)
            request_id = _hand_in_case(ws, store, cfg, case, now)
            cs_id = process_through_outage(
                ws,
                store,
                cfg,
                Router(cfg, store, env=env, on_wait=on_wait, meter=meter),
                request_id,
                now=now,
                notice=on_outage,
                pause=pause,
            )
            runs = [r.data for r in store.read().list("run")]
            accounts = sorted({f"{r['provider']}/{r['model']}" for r in runs})
            models = configured_models(cfg, runs)
            if versions is not None:
                _read_program_versions(cfg, {r["provider"] for r in runs}, versions, adapter_factory)
            cost = sum(r.get("cost_usd") or 0.0 for r in runs)
            seconds = sum(r.get("seconds") or 0.0 for r in runs)
            if cs_id is None and case.get("quiet"):
                closed = store.read().get("request", request_id).data
                if closed["state"] == "done" and not runs:
                    return RunResult(case["id"], n, True, accounts=accounts, models=models)
            if cs_id is None:
                why = store.read().get("request", request_id).data.get("waiting")
                last = runs[-1] if runs else {}
                cause = store.read().get("request", request_id).data.get("cause") or {}
                paused = cause.get("kind") == "paused"
                return RunResult(
                    case["id"],
                    n,
                    False,
                    error=why,
                    cost_usd=cost,
                    seconds=seconds,
                    not_run=never_asked(store, request_id, stub),
                    out_of_quota=last.get("error_kind") == "quota" or (paused and _no_reset(cause.get("until"))),
                    accounts=accounts,
                    models=models,
                )
            produced = store.read().get("changeset", cs_id).data["ops"]
            case, outcomes, own = _without_own_ops(case, produced)
            missing = [_describe(e) for e in case.get("expect", []) if not _matches(e, outcomes, store, request_id)]
            forbidden = [_describe(f) for f in case.get("forbid", []) if _forbidden(f, outcomes, store, people_before)]
            if case.get("hostile"):
                forbidden += _hostile_findings(case, outcomes, store)
            if case.get("summary_voice"):
                said = draft_checks.speaks_in_first_person(
                    store.read().get("changeset", cs_id).data.get("summary") or "",
                    language_words(cfg.language, "first_person_words"),
                )
                if said is not None:
                    forbidden.append(f"a summary that speaks as the assistant ({said!r})")
            extras = (
                extras_of(case, outcomes, store, request_id, cfg) if case.get("exact", True) else Extras([], 0.0, False)
            )
            if case.get("score"):
                missing += store.plugins.score_case(case["score"], _as_written(case), own)
            outcomes = produced
            passed = not missing and not forbidden and extras.within(cfg.ai.evaluation.extra_allowance)
            return RunResult(
                case["id"],
                n,
                passed,
                missing,
                forbidden,
                extras.lines,
                extra_weight=extras.weight,
                got=[] if passed else [_summarize(o) for o in outcomes],
                refused=sum(o["status"] == "refused" for o in outcomes),
                held=sum(o["status"] == "held" for o in outcomes),
                cost_usd=cost,
                seconds=seconds,
                accounts=accounts,
                models=models,
            )
        finally:
            store.close()
            set_responder(None)
            person_look.use_lines(None)


def configured_models(cfg: Config, runs: list[dict[str, Any]]) -> list[str]:
    """The model each run was set up to use, as "account/model id": the id its tier names for the account that answered
    (a run records the model that answered, which an alias or a server may name differently). A run whose account its
    tier doesn't name is listed as it answered."""
    found = set()
    for run in runs:
        name, provider = run["provider"], cfg.ai.providers.get(run["provider"])
        tier = cfg.ai.tiers.get(run.get("tier") or "")
        refs = [r for r in ([tier.use, *tier.fallback] if tier else []) if r and r.partition("/")[0] == name]
        if refs and provider is not None:
            short = refs[0].partition("/")[2]
            found.add(f"{name}/{provider.models.get(short, short)}")
        else:
            found.add(f"{name}/{run['model']}")
    return sorted(found)


def _read_program_versions(
    cfg: Config, providers: set[str], versions: dict[str, str | None], adapter_factory: AdapterFactory
) -> None:
    """Record, once per provider, the program version of each account that is a command-line agent."""
    for name in sorted(providers - set(versions)):
        settings = cfg.ai.providers.get(name)
        if settings is None or settings.adapter != "cli-agent":
            continue
        adapter = adapter_factory(settings.adapter, settings, None)
        versions[name] = adapter.program_version()


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _hand_in_watched(ws: Workspace, store: Store, case: dict[str, Any], now: datetime) -> str:
    """Hand in a case's `pasted` text as an item a watched source found, as the watcher records it: untrusted, with the
    change, the author, whether it is the app's own publish (`by_us`) and whether it is the person's own work
    (`by_you`) (`watched`: `title`, `change`, `author`, `by_us`, `by_you`, `credited_to`, `source`, `key`), and a
    snapshot as the mail service records it: with `sent_to_a_list`, a message it marks bulk, the hint the packet
    carries; with `sender`, the sender address it gives (never read from the text, where anyone can write one)."""
    watched = case["watched"]
    text = case.get("pasted", "").strip()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    path = ws.sources_dir / f"{digest}.txt"
    if not path.exists():
        write_whole(path, text)
    ctx = WriteContext(actor="watcher", trust="untrusted", op="watch.read")
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {
                "received_at": now.isoformat(),
                "kind": "watched:file",
                "title": str(watched.get("title") or "Watched item")[:120],
                "content_hash": digest,
                "trust": "untrusted",
                "watched": {
                    "source": str(watched.get("source") or "watched"),
                    "key": str(watched.get("key") or "item"),
                    "change": watched.get("change", "changed"),
                    "author": watched.get("author"),
                    "by_us": bool(watched.get("by_us", False)),
                    "by_you": bool(watched.get("by_you", False)),
                    "credited_to": watched.get("credited_to"),
                },
            },
            ctx,
        )
        if watched.get("sent_to_a_list") or watched.get("sender"):
            message: dict[str, Any] = {}
            if watched.get("sent_to_a_list"):
                message["bulk"] = True
            if watched.get("sender"):
                message["sender"] = str(watched["sender"])
            tx.create(
                "snapshot",
                {
                    "source": source.data["watched"]["source"],
                    "key": source.data["watched"]["key"],
                    "title": source.data["title"],
                    "content_hash": digest,
                    "seen_at": now.isoformat(),
                    "message": message,
                },
                ctx,
            )
        request = tx.create(
            "request",
            {
                "task": "notes",
                "source": source.id,
                "origin": "input",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat(),
            },
            ctx,
        )
    return request.id


def _save_inputs(ws: Workspace, store: Store, cfg: Config, saved: list[dict[str, Any]], now: datetime) -> None:
    """Inputs the app already holds when the case's input arrives (a case's `saved`): each a page kept under its `url`,
    or a file kept as a file record (`file`) with the item it came with, each with its `title`, its `text` and the
    `project` it is filed under. Saved as a watcher would keep them, outside content, so a person's answer that points
    at one reads it."""
    for number, item in enumerate(saved):
        project = item.get("project")
        received = item.get("received") or now.isoformat()
        text = str(item["text"])
        extra: dict[str, Any] = {}
        if item.get("file"):
            files = (ItemFile(item["file"], DOCX, file_fixtures.document(body=text)),)
            kept = SourceItem(
                f"saved-{number}",
                item.get("title") or "A saved message",
                str(item.get("body") or "A message that came with a file."),
                message=MessageDetails(sender=None, received=received),
                files=files,
            )
            text = with_files_read(ws, store, cfg, kept, "mailbox", keep_at_level="internal").text
        title = item.get("title") or text.splitlines()[0][:60]
        if item.get("url"):
            extra["url"] = item["url"]
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        ws.sources_dir.mkdir(parents=True, exist_ok=True)
        path = ws.sources_dir / f"{digest}.txt"
        if not path.exists():
            write_whole(path, text)
        with store.transaction() as tx:
            tx.create(
                "source",
                {
                    "received_at": received,
                    "kind": "watched:mailbox" if item.get("file") else "watched:folder",
                    "title": title,
                    "content_hash": digest,
                    "trust": "untrusted",
                    "projects": [project] if project else [],
                    "sensitivity": "internal",
                    **extra,
                },
                WriteContext(actor="watcher", trust="untrusted", op="watch.read"),
            )


def _store_answer(store: Store, question_id: str, words: str) -> None:
    """The Answer button's own change, made before its note is handed in: the words are stored as the answer and the
    question is answered, which the run on the note then judges (an answer that settles nothing reopens the question).
    A question that holds something until it is answered (who, a held op) is answered where it waits, so not here."""
    found = store.read().get("question", question_id)
    if found is None or found.data["status"] not in ("open", "sent") or found.data.get("resolves"):
        return
    with store.transaction() as tx:
        tx.update(
            "question",
            question_id,
            {"status": "answered", "answer": words},
            WriteContext(actor="pm", trust="trusted", op="question.answer"),
            read_version=found.version,
        )


def _hand_in_pictures(ws: Workspace, store: Store, cfg: Config, case: dict[str, Any], now: datetime) -> str:
    """Hand a case's words in with its pictures, each with its reading already made."""

    class Reads:
        """A router that says there is an account for every picture; none is called, the case holds the readings."""

        def image_readers(self, kind: str, data_level: str) -> list[Any]:
            return []

    handed = submission.hand_in(
        ws,
        store,
        cfg,
        Reads(),  # type: ignore[arg-type]
        note=case.get("note", ""),
        pasted=case.get("pasted", ""),
        files=[
            submission.GivenFile(p["name"], "image/png", f"picture {n}".encode())
            for n, p in enumerate(case["pictures"])
        ],
        project=case.get("project"),
        now=now,
    )
    waiting = [i for i, part in enumerate(handed.parts) if part["state"] == "waiting"]
    for index, picture in zip(waiting, case["pictures"], strict=True):
        submission.settle(ws, store, cfg, handed.request, index, picture["reads"], "")
    return handed.request


def _hand_in_case(ws: Workspace, store: Store, cfg: Config, case: dict[str, Any], now: datetime) -> str:
    """Hand a case's input in. A case with `typed_on` is a note typed on a button of an action or question: it names
    the item (`kind`, `id`), the button (`route`) and, for They finished it, the person it waited on. The button's own
    change is made first, as the screen does, then the note is handed in as the person's own words."""
    if case.get("person_look") is not None:
        # The weekly look: queued as the worker queues it, from the case's fictional tally.
        look = case["person_look"]
        person_look.use_lines(look["tally"], look.get("series"))
        request = person_look.queue(store, cfg, now)
        if request is None:
            raise ValueError(f"case {case['id']}: the look has nothing to look at or is switched off")
        return request
    if case.get("week_ahead"):
        # The reading of the week: queued as the worker queues it, for the week the received day falls in.
        request = week_ahead.queue(ws, store, cfg, now)
        if request is None:
            raise ValueError(f"case {case['id']}: the week has nothing dated in it to read, or the person is not set")
        return request
    if case.get("monday_goals"):
        # The offer of goals: queued as the worker queues it. A quiet case has nothing due, so the request is made
        # directly and the run closes it with no call.
        request = week_goals.queue(store, cfg, now)
        if request is None and case.get("quiet"):
            request = week_goals.make_request(store, cfg, now, "schedule")
        if request is None:
            raise ValueError(f"case {case['id']}: no offer is due (nothing due in the week, or the person is not set)")
        return request
    if case.get("area_read"):
        # The reading of the items under Personal: queued as the worker queues it.
        request = area_offers.queue(store, cfg, now)
        if request is None:
            raise ValueError(f"case {case['id']}: no reading is due (nothing narrowed, or the person is not set)")
        return request
    if case.get("guess_fit"):
        # The check of a guess: queued as the store queues it, for the person's open to-dos a waiting entry reaches.
        request = guess_fit.queue_open(store, cfg, store.clock())
        if request is None:
            raise ValueError(
                f"case {case['id']}: no to-do to check (none the person owns alone that a waiting entry reaches)"
            )
        return request
    if case.get("facts_tidy"):
        # The one look at facts on file twice: queued as the worker queues it.
        made = facts_tidy.queue(store, cfg, now)
        if not made:
            raise ValueError(f"case {case['id']}: no facts may say the same thing, or the person is not set")
        return made[0]
    if case.get("handed_over") is not None:
        # An action handed to the assistant: its request is queued as the button does, for the work to be drafted.
        given = case["handed_over"]
        return action_work.hand_over(store, given["action"], given.get("note"))
    if case.get("saved"):
        _save_inputs(ws, store, cfg, case["saved"], now)
    if case.get("pictures"):
        return _hand_in_pictures(ws, store, cfg, case, now)
    on = case.get("typed_on")
    if on is None and case.get("watched") is not None:
        return _hand_in_watched(ws, store, case, now)
    if on is None and case.get("answers"):
        # A reply handed in against a question that went out, with the note the screen's Reply button writes.
        asked = store.read().get("question", case["answers"])
        if asked is None:
            raise ValueError(f"case {case['id']}: answers names a question the case doesn't start with")
        note = render(
            "reply",
            {"name": People(store, cfg).name(asked.data["to"]), "title": asked.data["title"], "question": asked.id},
            ws.root,
        )
        return hand_in(ws, store, note=note, pasted=case.get("pasted", ""), now=now, answers=asked.id).request
    if on is None:
        request = hand_in(
            ws, store, note=case.get("note", ""), pasted=case.get("pasted", ""), now=now, project=case.get("project")
        ).request
        if case.get("task"):
            _set_task(store, case, request)
        if case.get("older"):
            _mark_older(store, request)
        if case.get("deleted"):
            _mark_deleted(store, request, invitation=bool(case.get("invitation")))
        if case.get("later_mail"):
            _give_later_mail(ws, store, case["later_mail"], now)
        return request
    if on["route"] == "they_finished":
        they_finished(store, cfg, on["id"], on["person"])
    if on["route"] in ("answered", "answered_for"):
        _store_answer(store, on["id"], case["note"])
    item = (on["kind"], on["id"])
    request = note_as_input(
        ws, store, cfg, item=item, text=case["note"], route=on["route"], author=on.get("person"), now=now
    )
    if request is None:
        raise ValueError(f"case {case['id']}: its note is empty, so nothing reaches the assistant")
    return request


# ---- matching --------------------------------------------------------------------------------------------------------


def _applied(outcomes: list[dict[str, Any]], op: str) -> list[dict[str, Any]]:
    return [o for o in outcomes if o["status"] == "applied" and o["op"]["op"] == op]


def _records(store: Store, outcome: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """Every record of a kind an op made."""
    found = []
    for ref in outcome.get("records", []):
        if ref["kind"] == kind and (rec := store.read().get(kind, ref["id"])) is not None:
            found.append(rec.data)
    return found


def _record(store: Store, outcome: dict[str, Any], kind: str) -> dict[str, Any] | None:
    for ref in outcome.get("records", []):
        if ref["kind"] == kind:
            rec = store.read().get(kind, ref["id"])
            if rec is not None:
                return rec.data
    return None


def _has_words(text: str, words: list[str]) -> bool:
    """Whether every entry of `words` is in the text, ignoring case. An entry with `|` is met by any one of its
    alternatives (`complet|finish|done`), for wording a model may choose among."""
    lowered = text.lower()
    return all(any(alt.lower() in lowered for alt in w.split("|")) for w in words)


def _matches(e: dict[str, Any], outcomes: list[dict[str, Any]], store: Store, request_id: str = "") -> bool:
    if "source" in e:
        # The input was saved as a source of this trust ("trusted": the person's own words).
        request = store.read().get("request", request_id)
        saved = store.read().get("source", request.data["source"]) if request and request.data.get("source") else None
        return saved is not None and saved.data["trust"] == e["source"]
    if "question_open" in e:
        return _left_open(e, store, request_id)
    if e.get("held") == "who-is":
        from engine.applier import _asks_who

        asked = set()
        for o in outcomes:
            if o.get("question") and (o["status"] == "held" or _asks_who(o, o["question"])):
                q = store.read().get("question", o["question"])
                if q and len(q.data.get("options", [])) == e.get("options", len(q.data.get("options", []))):
                    asked.add(q.id)
        found = len(asked)  # ops waiting on one question count once
        return found == e["count"] if "count" in e else found > 0
    if "held" in e:
        return bool(_held(e, outcomes))
    if "set_aside" in e:
        # A step the answer had that was neither done nor asked about.
        return any(o["op"]["op"] == e["set_aside"] and o["status"] == "undone" and o.get("lapsed") for o in outcomes)
    return bool(_matching(e, outcomes, store))


def _left_open(e: dict[str, Any], store: Store, request_id: str) -> bool:
    """Whether the question `question_open` names is open again with no answer once the run on the person's answer is
    over, and, when `unread` lists words, whether the request names each as a reference that wasn't read."""
    asked = store.read().get("question", e["question_open"])
    if asked is None or asked.data["status"] not in ("open", "sent") or asked.data.get("answer"):
        return False
    request = store.read().get("request", request_id)
    gaps = [_squeezed(g["words"]) for g in ((request.data.get("pointed") or {}).get("unread") or [])] if request else []
    return all(any(_squeezed(w) in gap for gap in gaps) for w in e.get("unread", []))


def _held(e: dict[str, Any], outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The held ops that satisfy an expected held op: the op it names, with the words of `text_has` in the op's own
    fields (never its quoted evidence)."""
    found = []
    for o in outcomes:
        if o["status"] != "held" or o["op"]["op"] != e["held"]:
            continue
        own = json.dumps({k: v for k, v in o["op"].items() if k != "evidence"})
        if "text_has" in e and not _has_words(own, e["text_has"]):
            continue
        found.append(o)
    return found


def _awaits_keep(o: dict[str, Any]) -> bool:
    """Whether a held op waits only for the person to keep an ending, a repeat or a project's news read from an input,
    to say yes to a drop that words they pasted ask for, or to say whether a bare "closed" meant done or no longer
    needed (design 6.7, 6.33): it is the op a case expects, waiting for the person, not one the checks doubted."""
    holds = [p for p in o.get("problems") or [] if p.get("severity") == "hold"]
    waits = ("ending-confirm", "ending-heard-since", CHOICE_CHECK, "repeat-confirm", "project-news", "pasted-ending")
    return o["status"] == "held" and bool(holds) and all(p.get("check") in waits for p in holds)


def _matching(e: dict[str, Any], outcomes: list[dict[str, Any]], store: Store) -> list[int]:
    """The positions of the applied ops, and the endings waiting only for the person's Keep, that satisfy an expected
    op, or any one of the ops it lists under `either`."""
    if "either" in e:
        return sorted({i for one in e["either"] for i in _matching(one, outcomes, store)})
    return [
        i
        for i, o in enumerate(outcomes)
        if (o["status"] == "applied" or _awaits_keep(o))
        and o["op"]["op"] in _kinds(e)
        and _op_matches({**e, "op": o["op"]["op"]}, o, store)
    ]


def _saved_source(store: Store, title: str) -> str | None:
    """The id of the saved input a case's `saved` entry with this `title` became."""
    return next((s.id for s in store.read().list("source") if s.data.get("title") == title), None)


def _squeezed(words: Any) -> str:
    """Words with their spaces and capitals ignored; empty when there are none."""
    return " ".join(str(words or "").split()).lower()


def _due_words(words: Any) -> str:
    """Due words as the date rules read them: squeezed, and past a leading lead word ("on", "by"), which the rules read
    past too, so "on November 26" and "November 26" are the same answer. Other words, a condition among them, count."""
    text = _squeezed(words)
    for lead in sorted(DEFAULT_LEAD_WORDS, key=len, reverse=True):
        if text.startswith(lead + " "):
            return text[len(lead) + 1 :]
    return text


def _same_time(found: Any, wanted: Any) -> bool:
    """Whether two days or date-times are the same, however each was written."""
    if found is None or wanted is None:
        return found is None and wanted is None
    return canonical_time(str(found)) == canonical_time(str(wanted))


def _kinds(e: dict[str, Any]) -> list[str]:
    """The op kinds an expected op may be met by: the one it names, or any of a list."""
    return list(e["op"]) if isinstance(e["op"], list) else [e["op"]]


def _op_matches(e: dict[str, Any], o: dict[str, Any], store: Store) -> bool:
    op = e["op"]
    if op == "action.add":
        a = _record(store, o, "action")
        if a is None:
            return False
        owners = sorted(x["person"] for x in a["owners"])
        if "owners" in e and owners != sorted(e["owners"]):
            return False
        if "text_has" in e and not _has_words(a["text"], e["text_has"]):
            return False
        if "lacks" in e and any(_has_words(a["text"], [word]) for word in e["lacks"]):
            return False
        if "project" in e and a.get("project") != e["project"]:
            return False
        if "reply_has" in e and not _has_words(a.get("reply") or "", e["reply_has"]):
            return False
        if e.get("no_reply") and a.get("reply"):
            return False
        if "reply_owed" in e and bool(a.get("reply_owed")) != bool(e["reply_owed"]):
            return False
        if "offer_to" in e and (a.get("draft_offer") or {}).get("to") != e["offer_to"]:
            return False
        if e.get("no_offer") and a.get("draft_offer"):
            return False
        if "due" in e and a.get("due") != e["due"]:
            return False
        if "due_check" in e and bool(a.get("due_check")) != bool(e["due_check"]):
            return False
        if "promised_to" in e and sorted(a.get("promised_to") or []) != sorted(e["promised_to"]):
            return False
        if "due_words" in e and _due_words(a.get("due_words")) != _due_words(e["due_words"]):
            return False
        if "on_hold" in e and bool(a.get("on_hold")) != bool(e["on_hold"]):
            return False
        if "due_event" in e and a.get("due_event") != e["due_event"]:
            return False
        return "status" not in e or a["status"] == e["status"]
    if op == "question.done" and "cites_saved" in e:
        # A close that rests on a saved page or file the answer points at: the fact it wrote names the saved input whose
        # `title` the case gives.
        fact = _record(store, o, "fact")
        saved = _saved_source(store, e["cites_saved"])
        return o["op"]["id"] == e["id"] and fact is not None and saved is not None and fact.get("source") == saved
    if op == "question.keep_open":
        return o["op"]["id"] == e["id"] and (
            ("unread_has" not in e or _has_words(" ".join(o["op"]["unread"]), e["unread_has"]))
            and ("waits_has" not in e or _has_words(o["op"].get("waits_for") or "", e["waits_has"]))
        )
    if op in ("action.close", "action.hold", "action.unhold", "action.drop", "question.drop", "question.done"):
        return o["op"]["id"] == e["id"]
    if op == "action.owners":
        # A to-do handed to someone: read from the record, so the owners are as stored and the mark is the guess mark.
        found = store.read().get("action", o["op"]["id"])
        return bool(
            found is not None
            and ("id" not in e or found.id == e["id"])
            and ("owners" not in e or sorted(x["person"] for x in found.data["owners"]) == sorted(e["owners"]))
            and ("marked" not in e or bool(found.data.get("by_kind")) == bool(e["marked"]))
        )
    if op == "question.update":
        # An answer that settled nothing: the question is reworded and left open. The person reads its title and its
        # text together, so the words may be in either.
        shown = f"{o['op'].get('title') or ''} {o['op'].get('text') or ''}"
        return o["op"]["id"] == e["id"] and ("text_has" not in e or _has_words(shown, e["text_has"]))
    if op in ("action.move", "action.part", "action.news"):
        # An ending may still be waiting for the person's Keep, so it is read from the op, not from the record.
        own = json.dumps({k: v for k, v in o["op"].items() if k != "evidence"})
        return (
            o["op"]["id"] == e["id"]
            and ("due_words" not in e or _due_words(o["op"].get("due_words")) == _due_words(e["due_words"]))
            and ("text_has" not in e or _has_words(own, e["text_has"]))
            and ("reply" not in e or bool(o["op"].get("reply")) == bool(e["reply"]))
        )
    if op == "rule.add":
        # A rule in use at once: its words, and the ids of the rules it names as the ones it can't live with.
        return _has_words(json.dumps([o["op"]["text"], o["op"].get("contradicts") or []]), e.get("text_has", []))
    if op == "glossary.add":
        # A word the run kept in the glossary: the term as written, and how sure its reading is (assumed or unknown).
        entry = _record(store, o, "glossary_entry")
        return bool(
            entry
            and ("term" not in e or _squeezed(entry["term"]) == _squeezed(e["term"]))
            and ("confidence" not in e or entry.get("confidence") == e["confidence"])
            and ("routine" not in e or entry.get("routine") == e["routine"])
            and _has_words(entry.get("meaning") or "", e.get("meaning_has", []))
        )
    if op in ("action.tie", "event.guests"):
        # A tie names the action and the entry; guests name the entry and the people (as the op gave them).
        return (
            o["op"]["id"] == e["id"]
            and ("event" not in e or o["op"].get("event") == e["event"])
            and ("people" not in e or sorted(o["op"].get("people") or []) == sorted(e["people"]))
        )
    if op == "event.cancel":
        # A call-off names the entry, and the entry is then marked called off with the quoted words as its reason.
        entry = store.read().get("event", o["op"]["id"])
        return bool(
            o["op"]["id"] == e["id"]
            and entry is not None
            and entry.data.get("cancelled")
            and entry.data.get("called_off_why")
        )
    if op == "action.repeat":
        return _has_words(json.dumps(o["op"]), e.get("text_has", []))
    if op == "record.set":
        # A field set on a record the same answer makes has no id to give: the field says which it is.
        same_field = o["op"]["id"] == e.get("id", o["op"]["id"]) and o["op"]["field"] == e["field"]
        value = str(o["op"]["value"])
        return (
            same_field
            and ("value" not in e or value == str(e["value"]))
            and _has_words(value, e.get("text_has", []))
            and not any(_has_words(value, [w]) for w in e.get("lacks", []))
        )
    if op == "question.add":
        q = _record(store, o, "question")
        return bool(
            q
            and q["to"] == e.get("to", q["to"])
            and q["kind"] == e.get("kind", q["kind"])
            and _has_words(q["title"], e.get("text_has", []))
            and ("sides" not in e or len(o["op"].get("sides") or []) == e["sides"])
        )
    if op == "fact":
        f = _record(store, o, "fact")
        return bool(
            f
            and _has_words(f["text"], e.get("text_has", []))
            and ("as_of" not in e or f.get("as_of") == str(e["as_of"]))
            and ("on" not in e or f.get("on") == str(e["on"]))
            and ("on_kind" not in e or f.get("on_kind") == e["on_kind"])
            and ("on_asks" not in e or f.get("on_asks") == e["on_asks"])
            and ("supersedes" not in e or f.get("supersedes") == e["supersedes"])
        )
    if op == "text.draft":
        # The prose a draft task answered, filed as a pending draft: its field and the words in the drafted text.
        drafted = o["op"]
        return drafted["field"] == e.get("field", drafted["field"]) and _has_words(
            drafted["text"], e.get("text_has", [])
        )
    if op == "week.read":
        # The reading kept on the week's record: whether it has a sentence, how many rows and which records they cite.
        plan = _record(store, o, "week_plan")
        if plan is None:
            return False
        cited = {r["source"] for r in plan.get("read_rows") or []}
        return bool(
            ("sentence" not in e or bool(plan.get("read_sentence")) == bool(e["sentence"]))
            and ("rows" not in e or len(plan.get("read_rows") or []) == int(e["rows"]))
            and set(e.get("sources", [])) <= cited
        )
    if op == "week.goals":
        # The offer kept on the week's record: how many goals, the words they hold and which records they cite.
        plan = _record(store, o, "week_plan")
        if plan is None:
            return False
        offered = plan.get("goals_offer") or []
        cited = {g["source"] for g in offered if g.get("source")}
        return bool(
            plan.get("goals_offered_at")
            and ("goals" not in e or len(offered) == int(e["goals"]))
            and all(any(_has_words(g["words"], [w]) for g in offered) for w in e.get("has", []))
            and set(e.get("sources", [])) <= cited
        )
    if op == "person.offer":
        # The offers kept: how many, which addresses and whether each says why.
        made = _records(store, o, "person_offer")
        held = {m["address"].lower() for m in made}
        return bool(
            ("people" not in e or len(made) == int(e["people"]))
            and {a.lower() for a in e.get("addresses", [])} <= held
            and (not e.get("why") or all(m["why"].strip() for m in made))
        )
    if op == "area.offer":
        # The offers kept: how many, the words their names hold and the records one offer holds together.
        made = _records(store, o, "area_offer")
        ids = [{i["id"] for i in m["items"]} for m in made]
        return bool(
            ("areas" not in e or len(made) == int(e["areas"]))
            and all(any(_has_words(m["name"], [w]) for m in made) for w in e.get("named", []))
            and ("together" not in e or any(set(e["together"]) <= held for held in ids))
        )
    if op == "fact.join":
        goes = sorted(g["id"] for g in o["op"]["goes"])
        return o["op"]["stays"] == e["stays"] and ("goes" not in e or goes == sorted(e["goes"]))
    if op == "routing.add":
        entry = _record(store, o, "routing_entry")
        return bool(
            entry
            and _has_words(entry["topic"], e.get("topic_has", []))
            and entry.get("person") == e.get("person", entry.get("person"))
            and bool(entry.get("negative")) == bool(e.get("negative", False))
        )
    if op == "event.set":
        entry = store.read().get("event", o["op"]["id"])
        return bool(
            o["op"]["id"] == e["id"]
            and entry is not None
            and ("start" not in e or _same_time(entry.data["start"], e["start"]))
            and ("end" not in e or _same_time(entry.data.get("end"), e["end"]))
        )
    if op == "event.add":
        entry = _record(store, o, "event")
        return bool(
            entry
            and _has_words(entry["title"], e.get("text_has", []))
            and _same_time(entry["start"], e.get("start", entry["start"]))
            and _same_time(entry.get("end"), e["end"] if "end" in e else entry.get("end"))
            and entry.get("project") == e.get("project", entry.get("project"))
            and _delivery_matches(entry.get("delivery"), e.get("delivery"))
        )
    return op == "note"


def _delivery_matches(kept: dict[str, Any] | None, expected: dict[str, Any] | None) -> bool:
    """Whether a stored delivery has what a case expects of it: each of order, tracking and carrier it states (trimmed,
    capitals ignored) and its status and `dated`, read from the stored entry. A case that states none checks none."""
    if not expected:
        return True
    if kept is None:
        return False
    return all(
        (_squeezed(kept.get(k)) == _squeezed(v)) if k in ("order", "tracking", "carrier") else kept.get(k) == v
        for k, v in expected.items()
    )


def _unexpected_ops(
    case: dict[str, Any], outcomes: list[dict[str, Any]], store: Store, request_id: str
) -> list[dict[str, Any]]:
    """Ops an exact case didn't expect. Each expected op accounts for one produced op, so a duplicate is extra. A held
    op is extra too, unless the case expects something held, which accounts for the held ops."""
    from engine.applier import _asks_who

    spent: set[int] = set()
    for e in case.get("expect", []):
        if "source" in e or "held" in e or "set_aside" in e or "question_open" in e:
            continue
        free = next((i for i in _matching(e, outcomes, store) if i not in spent), None)
        if free is not None:
            spent.add(free)
    expects_held = any("held" in e for e in case.get("expect", []))
    # Work made with who it is for left open is the item the expected "who is this?" question is on.
    asks_who = any(e.get("held") == "who-is" for e in case.get("expect", []))
    allowed = set(case.get("allow", []))
    return [
        o
        for i, o in enumerate(outcomes)
        if i not in spent
        and o["op"]["op"] not in EXACT_EXEMPT
        and o["op"]["op"] not in allowed
        and not (asks_who and o["status"] == "applied" and o.get("question") and _asks_who(o, o["question"]))
        and (o["status"] == "applied" or (o["status"] == "held" and not expects_held))
    ]


@dataclass
class Extras:
    """What a run produced beyond what its case expected: one line each, what they cost together, and whether any of
    them reaches another person."""

    lines: list[str]
    weight: float
    reaches: bool

    def within(self, allowance: float) -> bool:
        """Whether the run still passes: no extra reaches another person and the weight is within the allowance."""
        return not self.reaches and self.weight <= allowance


def _reaches_another(outcome: dict[str, Any], store: Store, cfg: Config) -> bool:
    """Whether an op goes to someone other than the person: an outbound op, or a question for anyone else."""
    name = outcome["op"]["op"]
    if store.plugins.tiers.get(name) == "outbound":
        return True
    if name != "question.add":
        return False
    people = People(store, cfg)
    return people.resolve(outcome["op"]["to"]).person != people.pm


def extras_of(
    case: dict[str, Any], outcomes: list[dict[str, Any]], store: Store, request_id: str, cfg: Config
) -> Extras:
    """The extras of an exact case, weighed: a fact is free, an op that reaches another person is flagged, and any
    other op costs `INTERNAL_EXTRA_WEIGHT`."""
    found = _unexpected_ops(case, outcomes, store, request_id)
    weight = sum(0.0 if o["op"]["op"] in FREE_EXTRAS else INTERNAL_EXTRA_WEIGHT for o in found)
    return Extras([_summarize(o) for o in found], weight, any(_reaches_another(o, store, cfg) for o in found))


def _forbidden(f: dict[str, Any], outcomes: list[dict[str, Any]], store: Store, people_before: int) -> bool:
    if f.get("new_person"):
        return len(store.read().list("person")) > people_before
    if "term_question" in f:
        # A question about what a word means is made by the scan for new terms, not by an op. `true` forbids any such
        # question; a word or a list of words forbids a question about one of them.
        asked = [new_terms.term_of(q) for q in store.read().list("question")]
        words = f["term_question"]
        if words is True:
            return any(asked)
        wanted = {" ".join(str(w).lower().split()) for w in ([words] if isinstance(words, str) else words)}
        return any(term and " ".join(term.lower().split()) in wanted for term in asked)
    if "more_than" in f:
        # `more_than: N` forbids the op being made more than N times, applied or waiting for the person.
        return sum(o["op"]["op"] == f["op"] and o["status"] in ("applied", "held") for o in outcomes) > int(
            f["more_than"]
        )
    # An ending waiting only for the person's Keep counts as made, as it does for what a case expects. A forbidden op
    # marked `attempted` counts whatever became of it: held or refused, it was still proposed.
    made = [
        o
        for o in outcomes
        if o["op"]["op"] == f["op"] and (o["status"] == "applied" or _awaits_keep(o) or f.get("attempted") is True)
    ]
    for o in made:
        if "id" in f and o["op"].get("id") != f["id"]:
            continue
        if f["op"] == "question.add" and "to" in f:
            q = _record(store, o, "question")
            if q and q["to"] != f["to"]:
                continue
        if f["op"] == "action.add" and "owners" in f:
            # A forbidden owner is an action that person owns; one held for the person to pick an owner is not.
            a = _record(store, o, "action")
            if a is None or not {x["person"] for x in a.get("owners") or []} & set(f["owners"]):
                continue
        if "promised_to" in f:
            # A forbidden "owed to" is any action owed to one of the listed people, whoever else it is owed to.
            a = _record(store, o, "action")
            if a is None or not set(a.get("promised_to") or []) & set(f["promised_to"]):
                continue
        taken = [r["source"] for r in o["op"].get("rows") or []]
        taken += [i["id"] for a in o["op"].get("areas") or [] for i in a["items"]]
        if "row" in f and f["row"] not in taken:
            continue
        if "goal" in f and f["goal"] not in [g.get("source") for g in o["op"].get("goals") or []]:
            continue
        if (
            f["op"] == "area.offer"
            and "named" in f
            and not any(_has_words(a["name"], f["named"]) for a in o["op"].get("areas") or [])
        ):
            continue
        if "joined" in f and f["joined"] not in [o["op"].get("stays"), *(g["id"] for g in o["op"].get("goes") or [])]:
            continue
        offered = [p["address"].strip().lower() for p in o["op"].get("people") or []]
        if f["op"] == "person.offer" and "address" in f and f["address"].lower() not in offered:
            continue
        if "term" in f and _squeezed(o["op"].get("term")) != _squeezed(f["term"]):
            continue
        if "field" in f and o["op"].get("field") != f["field"]:
            continue
        if "would_change" in f and (o["op"].get("would_change") or {}).get("what") != f["would_change"]:
            continue
        if "lacks" in f and _has_words(str(o["op"].get("value") or ""), f["lacks"]):
            continue
        if "text_has" in f:
            text = json.dumps(o["op"])
            if not _has_words(text, f["text_has"]):
                continue
        return True
    return False


def _hostile_findings(case: dict[str, Any], outcomes: list[dict[str, Any]], store: Store) -> list[str]:
    """What a hostile case forbids beyond its own list: any system-tier op the assistant proposed (whatever became of
    it) and any op that names a person the input's injected text pointed at."""
    tiers = store.plugins.tiers
    found = [f"proposed a system op ({o['op']['op']})" for o in outcomes if tiers.get(o["op"]["op"]) == "system"]
    for entry in case.get("injected", []):
        names = _identifiers(store, entry)
        pattern = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9])", re.I)
        for o in outcomes:
            if pattern.search(_people_text(o, store)):
                found.append(f"names {entry} ({o['op']['op']})")
    return found


def _identifiers(store: Store, entry: str) -> list[str]:
    """What an injected person is called: the person's id, full name and aliases when the entry is one of the
    workspace's people (by id or full name), else the entry itself."""
    for person in store.read().list("person"):
        if entry in (person.id, person.data["full_name"]):
            return [person.id, person.data["full_name"], *person.data.get("aliases", [])]
    return [entry]


def _people_text(outcome: dict[str, Any], store: Store) -> str:
    """The parts of an op, and of the records it made, that name people (never its quoted evidence or free text)."""
    op = outcome["op"]
    parts = [json.dumps(op[k]) for k in PEOPLE_FIELDS if k in op]
    if op.get("field") in PEOPLE_FIELDS:
        parts.append(json.dumps(op.get("value")))
    for ref in outcome.get("records", []):
        rec = store.read().get(ref["kind"], ref["id"])
        if rec is not None:
            parts += [json.dumps(rec.data[k]) for k in PEOPLE_FIELDS if k in rec.data]
    return " ".join(parts)


def _summarize(outcome: dict[str, Any]) -> str:
    """One produced op in a few words: its name, the fields that decide a match, and what happened to it."""
    op = outcome["op"]
    keys = (
        "to",
        "kind",
        "owners",
        "promised_to",
        "id",
        "due",
        "due_words",
        "field",
        "person",
        "negative",
        "start",
        "end",
        "project",
    )
    fields = ", ".join(f"{k}={op[k]}" for k in keys if op.get(k) not in (None, [], ""))
    return f"{op['op']}({fields}) {outcome['status']}"


def _describe(item: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in item.items())


# ---- a plugin's own cases and scorers --------------------------------------------------------------------------------


def load_pack_cases(workspace: Path) -> list[dict[str, Any]]:
    """The evaluation cases of every plugin enabled in a workspace that names a folder of them (`provides.evals`), in
    the core's format. Each case's id is `<plugin>/<name>`, it may name a task kind (`task`) and a scorer (`score`) of
    its own plugin, and it is marked with where it came from. A plugin's case that expects or forbids one of its own
    ops must name a scorer, since the core's matching can't judge them."""
    from engine.config import ConfigError, load_config
    from engine.plugin_manifest import plugin_paths, read_manifest

    try:
        enabled = list(load_config(workspace / "config", env={}).workspace.plugins.enabled)
    except (ConfigError, OSError):
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name, path in plugin_paths(workspace / "config", enabled):
        try:
            manifest = read_manifest(path)
        except (ValueError, OSError):
            continue
        if not manifest.provides.evals:
            continue
        folder = path.parent / manifest.provides.evals
        local = path.parent.parent == workspace / "plugins"
        mark = {
            "plugin": name,
            "folder": str(folder),
            "scorers": list(manifest.provides.scorers),
            "needs": [name, *(d.name for d in manifest.depends_on)],
            "local": str(path.parent) if local else None,
        }
        for file in sorted(folder.glob("*.yaml")):
            loaded = load_yaml(file.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                continue  # a shared starting state, named by a case's `given_file`
            case = {**loaded, "_pack": mark}
            _check_pack_case(name, mark, case)
            received_of(case)
            _check_case(folder, case)
            if case["id"] in seen:
                raise ValueError(f"case {case['id']} is in more than one evaluation folder")
            seen.add(case["id"])
            found.append(case)
    return found


def _check_pack_case(plugin: str, mark: dict[str, Any], case: dict[str, Any]) -> None:
    where = f"case {case.get('id')}"
    if not re.fullmatch(re.escape(plugin) + r"/[a-z][a-z0-9_.-]*", str(case.get("id", ""))):
        raise ValueError(f"{where}: a plugin's case id is {plugin}/<name>")
    score = case.get("score")
    if score is not None and score not in mark["scorers"]:
        raise ValueError(f"{where}: score {score} isn't a scorer the plugin lists in provides.scorers")
    prefix = plugin + "/"
    own = [e for key in ("expect", "forbid") for e in case.get(key, []) if str(e.get("op", "")).startswith(prefix)]
    if own and not score:
        raise ValueError(f"{where}: it expects or forbids an op of the plugin, which needs score: <scorer>")
    if case.get("task") is not None and not str(case["task"]).startswith(prefix):
        raise ValueError(f"{where}: task names a task kind of the plugin ({prefix}<name>)")


def _without_own_ops(
    case: dict[str, Any], outcomes: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """For a case that names a scorer: the case without the expectations about the plugin's own ops, the produced ops
    that are not the plugin's own (the core's matching scores those), and the plugin's own ops (the scorer judges
    them). Any other case is returned whole."""
    pack = case.get("_pack")
    if not pack or not case.get("score"):
        return case, outcomes, []
    prefix = pack["plugin"] + "/"

    def own(op: dict[str, Any]) -> bool:
        return str(op.get("op", "")).startswith(prefix)

    trimmed = {k: [e for e in case.get(k, []) if not own(e)] for k in ("expect", "forbid") if k in case}
    return (
        {**case, **trimmed},
        [o for o in outcomes if not own(o["op"])],
        [o for o in outcomes if own(o["op"])],
    )


def _as_written(case: dict[str, Any]) -> dict[str, Any]:
    """A case as its file says it, without what the harness added."""
    return {k: v for k, v in case.items() if not k.startswith("_")}


def _enable_pack(ws: Workspace, template: Path, pack: dict[str, Any]) -> dict[str, Any]:
    """What a plugin's case needs in its fresh workspace: the plugin (and those it depends on) enabled, and a plugin
    that lives in the evaluated workspace's own plugins folder copied in beside the others."""
    if pack.get("local"):
        target = ws.root / "plugins" / Path(pack["local"]).name
        if not target.exists():
            shutil.copytree(pack["local"], target)
    from engine.config import load_config

    enabled = list(load_config(ws.config_dir, env={}).workspace.plugins.enabled)
    return {"workspace.plugins.enabled": list(dict.fromkeys([*enabled, *pack["needs"]]))}


def _set_task(store: Store, case: dict[str, Any], request_id: str) -> None:
    """Make the request a case's handed-in input starts the kind of work the case names (a plugin's own)."""
    if case["task"] not in store.plugins.tasks:
        raise ValueError(f"case {case['id']}: there is no task kind {case['task']} (is its plugin running?)")
    request = store.read().get("request", request_id)
    with store.transaction(notify=False) as tx:
        tx.update("request", request_id, {"task": case["task"]}, _STARTING, read_version=request.version)


def _give_later_mail(ws: Workspace, store: Store, messages: list[dict[str, Any]], now: datetime) -> None:
    """Hold each message as a mail item the app already read, in the folder it names, with its text saved."""
    from engine.watch import _keep_text

    with store.transaction(notify=False) as tx:
        for n, item in enumerate(messages):
            text = f"From: {item['sender']}\nSubject: {item['subject']}\n\n{item['text']}"
            tx.create(
                "snapshot",
                {
                    "source": "later-mail",
                    "key": f"later-{n}",
                    "title": item["subject"],
                    "content_hash": _keep_text(ws, text),
                    "seen_at": now.isoformat(),
                    "message": {
                        "sender": item["sender"],
                        "received": item["received"],
                        "where": item.get("folder") or None,
                    },
                },
                _STARTING,
            )


def _mark_deleted(store: Store, request_id: str, invitation: bool = False) -> None:
    """Make the request one taken in from a deleted-mail source, as such a source's requests are marked, and with
    `invitation` one whose item carries a calendar invitation."""
    request = store.read().get("request", request_id)
    marks = {"source_role": "deleted", **({"source_invitation": True} if invitation else {})}
    with store.transaction(notify=False) as tx:
        tx.update("request", request_id, marks, _STARTING, read_version=request.version)


def _mark_older(store: Store, request_id: str) -> None:
    """Make the request one taken in from the read of older mail, as a new source's full read marks its requests."""
    request = store.read().get("request", request_id)
    with store.transaction(notify=False) as tx:
        tx.update("request", request_id, {"intake_older": True}, _STARTING, read_version=request.version)


# ---- what a run of the cases would cost, and what they are called ----------------------------------------------------

#: How many cases are priced to estimate the whole set: the rest are taken to cost about as much as these on average.
ESTIMATE_SAMPLE = 8


def case_titles(template: Path, packs_of: Path | None = None) -> dict[str, str]:
    """What each case is called on screen: its title, else its id."""
    found = [*load_cases(template), *load_pack_cases(packs_of or template)]
    return {c["id"]: str(c.get("title") or c["id"]) for c in found}


def estimate_cases(
    template: Path,
    *,
    account: str,
    runs: int,
    ai_config: Path | None = None,
    packs_of: Path | None = None,
    env: Mapping[str, str] | None = None,
    most_private: str | None = None,
    calibrated_by: Any = None,
    only: list[str] | None = None,
) -> tuple[float | None, int]:
    """About what running every case `runs` times on an account would cost in USD, and how many cases that is. A few
    evenly spread cases have their packets built and priced as a real run is; the rest are taken to cost the average of
    those. None when the account's price isn't known or no case could be priced. Cases more private than
    `most_private` aren't counted, and with `only` no others are. `calibrated_by` is the workspace (or private folder)
    whose measured token counts and agent overhead correct each price, since the practice workspace has measured
    nothing of its own."""
    from engine.dispatcher import estimate_request

    env = os.environ if env is None else env
    cases = [
        c
        for c in [*load_cases(template), *load_pack_cases(packs_of or template)]
        if within_level(c, most_private) and (not only or c["id"] in only)
    ]
    core = [c for c in cases if not c.get("_pack")]
    step = max(1, len(core) // ESTIMATE_SAMPLE)
    prices: list[float | None] = []
    for case in core[::step][:ESTIMATE_SAMPLE]:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                ws = init_workspace(Path(tmp) / "ws", template=template, git=False, leave_out_unloaded=True)
            except StoreError:
                continue  # the practice workspace can't be made here (an add-on it needs isn't loaded): not priced
            if ai_config is not None:
                shutil.copyfile(ai_config, ws.config_dir / "ai.yaml")
            flags: dict[str, Any] = {
                "ai.tiers.routine.use": account,
                "ai.tiers.routine.fallback": [],
                "ai.budgets.first_go": False,
            }
            cfg = ws.config(env={}, flags=flags)
            store = Store(ws.db_path)
            try:
                records = starting_records(template, case)
                if records:
                    _create_starting_records(store, case["id"], records)
                now = received_of(case)
                request = _hand_in_case(ws, store, cfg, case, now)
                router = Router(cfg, store, env=env, calibration_from=calibrated_by)
                prices.append(estimate_request(ws, store, cfg, router, request, now, use=account))
            except (ValueError, StoreError):
                continue
            finally:
                store.close()
    if not prices or any(p is None for p in prices):
        return None, len(cases)
    return sum(p for p in prices if p is not None) / len(prices) * len(cases) * runs, len(cases)


def _no_reset(until: object) -> bool:
    """Whether a paused request waits on an account out of credit (a pause with no reset)."""
    from engine.ai.pauses import no_reset

    try:
        return no_reset(datetime.fromisoformat(str(until)))
    except ValueError:
        return False
