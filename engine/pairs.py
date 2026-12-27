"""Learning pairs and the day-30 scenario (design 6.22 "Proving it", 6.16): fictional fixtures that check the assistant
doesn't repeat a corrected mistake, and doesn't over-learn either.

A pair is a file in a workspace's `pairs/` folder. It runs in a fresh copy of the workspace, in two halves.

    id, title
    skills: [dates, ...]      # the skills it proves (ids in engine/defaults/skills.yaml); a scenario has the same key
    data_level: internal      # optional: the level of its material (open, internal or restricted; default internal);
                              # measuring an account runs only the pairs it is allowed to see
    negative: true            # the later output must not change, whatever was learned
    pending: <why>            # the gap in the code that stops it passing; it is run only when named, and a test says
                              # it still fails, so the flag goes the day the gap is closed
    first:                    # (a) the mistake, the correction, what is learned
      received: '2026-10-08'  # when the input arrived, and the same keys a golden case has for its input:
      pasted / note / project / typed_on / watched, and `attached` (files read as the app reads attachments)
      given / given_file      # starting records (the evals folder's shared files are named by `given_file`)
      label: <name>           # lets a later step name this input's change
      wrong: {summary, ops}   # the mistake: a fixed answer, applied without any model (`fixed` is the same, for an
                              # input whose fixed answer is right). Leave it out when the proposal comes from the run
                              # itself (a term, who answers); that run is then the account's, and may be scored with
                              # expect / forbid / allow / exact / hostile / injected as a golden case is.
      before: [{received, <input keys>, answer: {...}, label}]  # inputs before it, with fixed answers; one may also
                              # have a `correction` of its own and `learn`, the fixed answer to it
      then: [{received, <input keys>, answer: {...}, label}]    # more inputs after it, with fixed answers
      correction:             # what the person does, through the same code the screens use
        kind: sent_back | undone | declined | answered | moved | dropped | picked_owner | not_a_project | part_of |
              new_person | set_aside | brought_in | asked | changed | sent_version | change_requested | handed_in
        note: ...             # the person's words; of: <label> (default: the first input's change)
        # moved/picked_owner/answered/dropped/asked/changed name a record: id or @action, @question, @event, @fact,
        # @held_question (the first one the input's change made); person / into / form / as the kind needs;
        # changed also gives `fields`, the person's own new values for it (a calendar entry's day, an action's due)
        # brought_in is marking the input's message as work after all, for the project named by `side` (optional)
        # handed_in is a note the person hands in that corrects what the assistant did ("Correction: the invitations
        # are <name>'s to send"), read with the fixed answer `answer`; what the applier records from it is the signal
        # change_requested is "Change this" on a question or to-do (`id`) with the person's words (`note`); the
        # assistant's fixed answer to it is `answer`, and it may change the other open items the rule covers
        # sent_version names a reply owed (`id`) whose draft the person copied; `note` is the message they actually
        # sent, which reaches the sent folder and is matched to the copy by the same rules as in the app
      # what was learned is active at once; what would give power (a rule, who may be written to, money) is a held
      # step, listed here as an entry with `status: held`
      expect_proposal: none | [{op, text_has, person, team, topic_has, negative, term, audience, origin, trust,
                                projects, scope, mail_from, optional}]
                              # mail_from is the address whose mail a lesson is kept for, or `none` for any mail
                              # a `text_has` / `topic_has` word with `|` is met by any one of its alternatives
                              # (`complet|finish|done`), each a case-insensitive part of the text
      keep: true | false | discard   # what the person does: true says yes to each held step (a proposed stance is
                              # `person.stance`, with `person` and `stance`), false does nothing, and discard says no
                              # to a held step and "That's wrong" to an active entry
      right: <words>          # with `keep: discard`, what the person types as right instead
      expect_learning: false  # no learning request may be queued
    later:                    # (b) a later, similar input, scored exactly like a golden case
      received, <input keys>, expect, forbid, allow, exact, hostile, injected
      packet_has / packet_lacks: [words]   # words the packet the account reads holds (any one of the alternatives
                                           # split at `|`), or must not hold
      expect_proposal: none | [...]        # what the later input itself may propose
      then: [{received, <input keys>}]     # more inputs of the same batch; every op counts together
    ideal:                    # the stand-in answers that make the stub run pass: no cost, and the plumbing is checked
      first: {...}            # the first run's answer when `wrong` is left out
      learn: {...}            # the learning run's answer
      later: {...} | [{...}, ...]   # the later input's answer, then one for each of its `then`

`thimbleby evaluate --pairs` runs each pair N times on the person's account. The first input's mistake and the setup
inputs are fixed answers; the learning run, the later input and a proposal from an input are the account's. The report
gives the pass rate per pair, the account, the agent's program version, what the harness kept after the learning
stage (each entry with where it reaches) and what the later run was given from what was learned. With the stub, each
stage answers from `ideal`, so every pair runs in the test suite.

A scenario (a file in `scenarios/`) is one input against the workspace as it is (day 1) and against it after a month
of history (day 30): `history` is a list of steps (`input` with a fixed answer, or `correct` with its `learn` answer,
each with `keep` as in a pair), `day1` and `day30` are scored like a
golden case, and `differences` lists what the history must change, each as an op that appears on one day and not on the
other.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine import follow_on, knowledge, learn, right_instead, set_aside
from engine.ai import pricing
from engine.ai.adapters import make_adapter
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person, decline_held, pick_owner, release
from engine.config import Config
from engine.contacts import all_values
from engine.corrections import answered_assistant, request_change
from engine.dispatcher import process_through_outage, send_back, signal, undo_changeset
from engine.evaluate import (
    ENTRY_EXTRA_WEIGHT,
    AdapterFactory,
    Extras,
    Kept,
    Report,
    RunResult,
    Spending,
    _counted,
    _create_starting_records,
    _describe,
    _forbidden,
    _hand_in_case,
    _has_words,
    _hostile_findings,
    _matches,
    _matching,
    _read_program_versions,
    _summarize,
    configured_models,
    extras_of,
    never_asked,
    not_made,
    received_of,
    starting_records,
    stopped,
)
from engine.extract import EXTENSIONS, read_file
from engine.extract import fixtures as file_fixtures
from engine.next_steps import NewPersonForm, add_new_person, file_under, not_a_project
from engine.records import REGISTRY
from engine.skills import check_level, check_named, within_level
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import Workspace, init_workspace
from engine.yaml_load import load_yaml

#: The kinds an entry the assistant learned can be: the four kinds of knowledge and standing rules.
ENTRY_KINDS: tuple[str, ...] = (*knowledge.KINDS, "rule")
#: The kind of entry each op that teaches one makes. What waits for the person's yes is no record yet: it is a held
#: change, shown here as an entry of its kind (`stance` for a proposed stance) so a pair scores it like the rest.
OP_ENTRY = {**knowledge.OP_KIND, "rule.add": "rule", "person.stance": "stance"}
CORRECTIONS = (
    "sent_back",
    "undone",
    "declined",
    "answered",
    "moved",
    "dropped",
    "picked_owner",
    "not_a_project",
    "part_of",
    "new_person",
    "set_aside",
    "brought_in",
    "asked",
    "changed",
    "sent_version",
    "change_requested",
    "handed_in",
)
#: The corrections that act on an earlier change, so they need one to exist.
CHANGE_CORRECTIONS = frozenset(
    {"sent_back", "undone", "declined", "not_a_project", "part_of", "set_aside", "brought_in"}
)
KEEPS = (True, False, "discard")
INPUT_KEYS = ("received", "pasted", "note", "project", "typed_on", "watched", "attached", "label")
_PERSON = WriteContext(actor="pm", trust="trusted", op="pair.person")
_FILE_KINDS = {
    "presentation": (file_fixtures.presentation, "x.pptx"),
    "document": (file_fixtures.document, "x.docx"),
    "pdf": (file_fixtures.pdf, "x.pdf"),
}


# ---- loading ---------------------------------------------------------------------------------------------------------


def _load_folder(template: Path, name: str) -> list[dict[str, Any]]:
    found = []
    for path in sorted((template / name).glob("*.yaml")):
        loaded = load_yaml(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"{path.name}: should hold one mapping")
        if loaded.get("id") != path.stem:
            raise ValueError(f"{path.name}: its id is {loaded.get('id')!r}; name the file after the id")
        found.append(loaded)
    return found


def load_pairs(template: Path) -> list[dict[str, Any]]:
    """The pairs in a workspace's `pairs/` folder, each checked."""
    pairs = _load_folder(template, "pairs")
    for pair in pairs:
        _check_pair(template, pair)
    return pairs


def load_scenarios(template: Path) -> list[dict[str, Any]]:
    """The scenarios in a workspace's `scenarios/` folder, each checked."""
    scenarios = _load_folder(template, "scenarios")
    for scenario in scenarios:
        _check_scenario(template, scenario)
    return scenarios


def _need(where: str, spec: Any, key: str, kind: type | tuple[type, ...] = dict) -> Any:
    value = spec.get(key) if isinstance(spec, dict) else None
    if not isinstance(value, kind):
        raise ValueError(f"{where}: {key} is missing or isn't the right shape")
    return value


def _check_input(where: str, spec: Any, *, answer: bool = False) -> None:
    if not isinstance(spec, dict):
        raise ValueError(f"{where}: an input is a mapping")
    received_of({"id": where, **spec})
    if not any(spec.get(k) for k in ("pasted", "note", "watched")):
        raise ValueError(f"{where}: an input needs pasted text, a note or a watched item")
    if answer and not isinstance(spec.get("answer"), dict):
        raise ValueError(f"{where}: a fixed input carries its `answer`")
    for attached in spec.get("attached") or []:
        if attached.get("kind") not in _FILE_KINDS:
            raise ValueError(f"{where}: an attached file is one of {', '.join(_FILE_KINDS)}")


def _check_proposals(where: str, spec: Any) -> None:
    if spec in (None, "none"):
        return
    if not isinstance(spec, list) or not all(isinstance(s, dict) and s.get("op") in OP_ENTRY for s in spec):
        raise ValueError(f"{where}: expect_proposal is `none` or a list of entries, each naming its op")


def _check_scoring(where: str, spec: dict[str, Any]) -> None:
    if not isinstance(spec.get("exact", True), bool):
        raise ValueError(f"{where}: exact is true or false")
    if not all(isinstance(op, str) for op in spec.get("allow", [])):
        raise ValueError(f"{where}: allow is a list of op names")
    if spec.get("injected") and not spec.get("hostile"):
        raise ValueError(f"{where}: injected names people only a hostile case checks; add hostile: true")
    if not spec.get("expect") and not spec.get("forbid"):
        raise ValueError(f"{where}: say what is expected or forbidden")


def _check_correction(where: str, spec: Any) -> None:
    if not isinstance(spec, dict) or spec.get("kind") not in CORRECTIONS:
        raise ValueError(f"{where}: a correction is one of {', '.join(CORRECTIONS)}")
    if spec["kind"] == "change_requested" and not (spec.get("id") and spec.get("note") and spec.get("answer")):
        raise ValueError(f"{where}: a change request names the item (id), the person's words (note) and the answer")
    if spec["kind"] == "handed_in" and not (spec.get("note") and spec.get("answer")):
        raise ValueError(f"{where}: a correcting note gives the person's words (note) and the answer")
    if spec["kind"] == "changed" and not (spec.get("id") and isinstance(spec.get("fields"), dict) and spec["fields"]):
        raise ValueError(f"{where}: an edit names the record (id) and the new values (fields)")


def _holds(text: str, words: str) -> bool:
    """Whether a packet holds a `packet_has` entry: any one of its alternatives split at `|`, exactly as written."""
    return any(part in text for part in words.split("|") if part)


def _fixed_answer(first: Mapping[str, Any]) -> Any:
    """The first input's fixed answer (`wrong`, or `fixed`), or None when the account reads it."""
    return first.get("wrong", first.get("fixed"))


def _check_pair(template: Path, pair: dict[str, Any]) -> None:
    where = f"pair {pair['id']}"
    check_named(where, pair.get("skills"))
    check_level(where, pair.get("data_level"))
    first, later, ideal = _need(where, pair, "first"), _need(where, pair, "later"), _need(where, pair, "ideal")
    _check_input(f"{where} first", first)
    starting_records(template, {"id": pair["id"], **first})
    if not isinstance(pair.get("negative", False), bool):
        raise ValueError(f"{where}: negative is true or false")
    if "pending" in pair and not (isinstance(pair["pending"], str) and pair["pending"].strip()):
        raise ValueError(f"{where}: pending says what is missing in the code")
    fixed = _fixed_answer(first)
    if ("wrong" in first or "fixed" in first) and not isinstance(fixed, dict):
        raise ValueError(f"{where}: wrong is an answer: a summary and its ops")
    if fixed is None:
        _need(f"{where} ideal", ideal, "first")
    if first.get("expect") or first.get("forbid"):
        _check_scoring(f"{where} first", first)
    for key in ("before", "then"):
        for n, step in enumerate(first.get(key) or []):
            _check_input(f"{where} first.{key}[{n}]", step, answer=True)
            if step.get("correction") is not None:
                if key == "then":
                    raise ValueError(f"{where} first.then[{n}]: only an input before the mistake is corrected too")
                _check_correction(f"{where} first.{key}[{n}]", step["correction"])
                _need(f"{where} first.{key}[{n}]", step, "learn")
    if first.get("correction") is not None:
        _check_correction(f"{where} first", first["correction"])
        if first.get("expect_learning", True):
            _need(f"{where} ideal", ideal, "learn")
    if first.get("keep", False) not in KEEPS:
        raise ValueError(f"{where}: keep is true, false or discard")
    if first.get("right") and first.get("keep") != "discard":
        raise ValueError(f"{where}: right is what the person types after That's wrong, so keep is discard")
    _check_proposals(f"{where} first", first.get("expect_proposal"))
    _check_input(f"{where} later", later)
    _check_scoring(f"{where} later", later)
    _check_proposals(f"{where} later", later.get("expect_proposal"))
    inputs = 1 + len(later.get("then") or [])
    for n, step in enumerate(later.get("then") or []):
        _check_input(f"{where} later.then[{n}]", step)
    answers = ideal.get("later")
    answers = answers if isinstance(answers, list) else [answers]
    if len(answers) != inputs or not all(isinstance(a, dict) for a in answers):
        raise ValueError(f"{where}: ideal.later needs one answer for each of the {inputs} later inputs")
    for key in ("packet_has", "packet_lacks"):
        if not all(isinstance(w, str) for w in later.get(key, [])):
            raise ValueError(f"{where}: {key} is a list of words")


def _check_scenario(template: Path, scenario: dict[str, Any]) -> None:
    where = f"scenario {scenario['id']}"
    check_named(where, scenario.get("skills"))
    check_level(where, scenario.get("data_level"))
    _check_input(f"{where} input", _need(where, scenario, "input"))
    starting_records(template, {"id": scenario["id"], **scenario})
    ideal = _need(where, scenario, "ideal")
    for day in ("day1", "day30"):
        _check_scoring(f"{where} {day}", _need(where, scenario, day))
        _need(f"{where} ideal", ideal, day)
    for n, step in enumerate(_need(where, scenario, "history", list)):
        if sum(key in step for key in ("input", "correct")) != 1:
            raise ValueError(f"{where} history[{n}]: a step is an `input` or a `correct`")
        if "input" in step:
            _check_input(f"{where} history[{n}]", step["input"], answer=True)
        else:
            _check_correction(f"{where} history[{n}]", step["correct"])
            _need(f"{where} history[{n}]", step, "learn")
    for n, diff in enumerate(_need(where, scenario, "differences", list)):
        if diff.get("day") not in (1, 30) or not isinstance(diff.get("expect"), dict) or not diff.get("why"):
            raise ValueError(f"{where} differences[{n}]: say the day (1 or 30), the op it expects, and why")


# ---- one run ---------------------------------------------------------------------------------------------------------


class _Stop(Exception):
    """A stage can't go on; its words are the failure."""


@dataclass
class _Done:
    request: str
    changeset: str | None


def _stub_flags() -> dict[str, Any]:
    return {
        "ai.providers.stub": {
            "adapter": "stub",
            "models": {"default": "scripted"},
            "allowed_data": ["open", "internal", "restricted"],
        },
        "ai.tiers.routine.use": "stub/default",
        "ai.tiers.routine.fallback": [],
        "ai.tiers.deep.use": "stub/default",
        "ai.tiers.deep.fallback": [],
    }


class _Play:
    """One workspace and what happens in it: inputs handed in and run, corrections made, proposals kept."""

    def __init__(
        self,
        template: Path,
        tmp: Path,
        name: str,
        *,
        account: str | None,
        stub: bool,
        env: Mapping[str, str],
        ai_config: Path | None,
        on_wait: Callable[[float], None] | None,
        on_outage: Callable[[str], None] | None = None,
        pause: Callable[[float], None] = time.sleep,
        meter: Any = None,
    ) -> None:
        self.name, self.stub, self.env, self.on_wait = name, stub, env, on_wait
        self.meter = meter  # counts what the person's own account is asked, never the stand-in's stages
        self.on_outage, self.pause = on_outage, pause
        self.ws: Workspace = init_workspace(tmp / "ws", template=template, git=False, leave_out_unloaded=True)
        if ai_config is not None:
            shutil.copyfile(ai_config, self.ws.config_dir / "ai.yaml")
        flags: dict[str, Any] = {"ai.budgets.first_go": False}  # a run is unattended, so it never waits for a first go
        self.fixed: Config = pricing.covered_by_the_persons_go(self.ws.config(env={}, flags=flags | _stub_flags()))
        if stub:
            self.live = self.fixed
        else:
            chosen: dict[str, Any] = {}
            for tier in ("routine", "deep") if account else ():
                chosen |= {f"ai.tiers.{tier}.use": account, f"ai.tiers.{tier}.fallback": []}
            self.live = pricing.covered_by_the_persons_go(self.ws.config(env={}, flags=flags | chosen))
        self.store = Store(self.ws.db_path)
        self.now: datetime | None = None
        self.live_requests: set[str] = set()
        self.labels: dict[str, str] = {}
        self.first_changeset: str | None = None
        self.last_changeset: str | None = None

    def close(self) -> None:
        self.store.close()
        set_responder(None)

    # -- time and ids

    def at(self, spec: Mapping[str, Any]) -> datetime:
        """The moment an input arrives: its own day, or later than anything that already happened."""
        when = received_of({"id": self.name, **spec})
        self.now = when if self.now is None or when > self.now else self.now
        return self.now

    def tick(self) -> datetime:
        """An hour after the last thing that happened, for what the person does next."""
        assert self.now is not None
        self.now = self.now + timedelta(hours=1)
        return self.now

    def made(self, changeset: str, kind: str) -> str:
        cs = self.store.read().get("changeset", changeset)
        for outcome in cs.data["ops"] if cs is not None else []:
            for record in outcome.get("records") or []:
                if record["kind"] == kind:
                    return record["id"]
        raise _Stop(f"the input's change made no {kind} to refer to")

    def held_index(self, changeset: str, op: str) -> int:
        cs = self.store.read().get("changeset", changeset)
        for outcome in cs.data["ops"] if cs is not None else []:
            if outcome["status"] == "held" and outcome["op"]["op"] == op:
                return outcome["index"]
        raise _Stop(f"the input's change holds no {op}")

    def ref(self, value: Any, changeset: str | None) -> Any:
        """A record the correction names: its id, or `@kind` for the first record of that kind the change made, or
        `@held_question` for the question asked about its first op with a part nobody knows, held or made."""
        if not (isinstance(value, str) and value.startswith("@")):
            return value
        if changeset is None:
            raise _Stop("there is no change to take a record from")
        word = value[1:]
        if word == "held_question":
            cs = self.store.read().get("changeset", changeset)
            found = next((o["question"] for o in cs.data["ops"] if o.get("question")), None)
            if found is None:
                raise _Stop("the input's change asks no question")
            return found
        return self.made(changeset, word)

    def changeset_of(self, label: str | None) -> str:
        found = self.labels.get(label) if label else self.first_changeset
        if found is None:
            raise _Stop("there is no earlier change to correct")
        return found

    # -- inputs

    def hand_in(self, spec: Mapping[str, Any], changeset: str | None) -> str:
        case: dict[str, Any] = {"id": self.name, **{k: v for k, v in spec.items() if k in INPUT_KEYS}}
        if case.get("typed_on"):
            case["typed_on"] = {k: self.ref(v, changeset) for k, v in case["typed_on"].items()}
        if spec.get("attached"):
            case["pasted"] = _with_files(case.get("pasted", ""), spec["attached"])
        return _hand_in_case(self.ws, self.store, self.fixed, case, self.at(spec))

    def run_input(self, spec: Mapping[str, Any], answer: Mapping[str, Any] | None, *, live: bool) -> _Done:
        """Hand an input in and let the assistant read it: with the account when `live`, else with the fixed answer."""
        request = self.hand_in(spec, self.last_changeset)
        return _Done(request, self.process(request, answer, live=live))

    def process(self, request: str, answer: Mapping[str, Any] | None, *, live: bool) -> str | None:
        cfg = self.live if live else self.fixed
        if live:
            self.live_requests.add(request)
        if answer is not None and (self.stub or not live):
            set_responder(lambda task, body=dict(answer): json.dumps(body))
        elif self.stub or not live:
            raise _Stop("no stand-in answer for this stage")
        else:
            set_responder(None)
        try:
            router = Router(cfg, self.store, env=self.env, on_wait=self.on_wait, meter=self.meter if live else None)
            done = process_through_outage(
                self.ws, self.store, cfg, router, request, now=self.now, notice=self.on_outage, pause=self.pause
            )
        finally:
            set_responder(None)
        if done is not None:
            self.last_changeset = done
        return done

    def waiting_reason(self, request: str) -> str:
        found = self.store.read().get("request", request)
        return (found.data.get("waiting") if found is not None else None) or "it did not finish"

    def refused(self, request: str) -> bool:
        return never_asked(self.store, request, self.stub)

    def spent(self, request: str) -> bool:
        """Whether the account's plan was used up on this request's last call, or it waits on an account whose plan
        was (a pause with no reset)."""
        from engine.ai.pauses import no_reset

        until = self._paused(request)
        return self._last_error(request) == "quota" or (until is not None and no_reset(until))

    def _paused(self, request: str) -> datetime | None:
        """When the account this request waits on resets, if it waits on a paused account."""
        found = self.store.read().get("request", request)
        cause = (found.data.get("cause") or {}) if found is not None else {}
        if cause.get("kind") != "paused" or not cause.get("until"):
            return None
        return datetime.fromisoformat(str(cause["until"]))

    def _last_error(self, request: str) -> str | None:
        runs = [r for r in self.store.read().list("run") if r.data.get("request") == request]
        return runs[-1].data.get("error_kind") if runs else None

    # -- corrections, learning, keeping

    def correct(self, spec: Mapping[str, Any]) -> list[str]:
        """Make a correction as the person would, through the code the screens use. Returns the signals it recorded."""
        before = {s.id for s in self.store.read().list("signal")}
        kind = spec["kind"]
        needs = kind in CHANGE_CORRECTIONS or spec.get("of") or self.first_changeset
        cs = self.changeset_of(spec.get("of")) if needs else None
        cfg, note = self.fixed, spec.get("note") or ""
        when = self.tick()
        ref = lambda key: self.ref(spec.get(key), cs)  # noqa: E731
        try:
            if kind == "sent_back":
                send_back(self.store, cs, note, now=when, undo_first=spec.get("undo", True))
            elif kind == "undone":
                undo_changeset(self.store, cs)
            elif kind == "declined":
                # The person keeps things as they are for the first op held for them (an ending read from an input).
                ops = self.store.read().get("changeset", cs).data["ops"]
                held = next((o["index"] for o in ops if o["status"] == "held"), None)
                if held is None:
                    raise _Stop("nothing was held for the person to decline")
                decline_held(self.store, cs, held, now=when)
            elif kind == "answered":
                if answered_assistant(self.store, cfg, ref("id"), note) is None:
                    raise _Stop("the answer was empty, so nothing is recorded")
            elif kind == "moved":
                apply_as_person(
                    self.store,
                    cfg,
                    [{"op": "question.move", "id": ref("id"), "to": ref("person")}],
                    "Asked someone else",
                )
            elif kind == "asked":
                op = {"op": "question.mark_sent", "id": ref("id")}
                apply_as_person(self.store, cfg, [op], "Marked a question as sent")
            elif kind == "dropped":
                op = "question.drop" if str(ref("id")).startswith("Q-") else "action.drop"
                apply_as_person(self.store, cfg, [{"op": op, "id": ref("id"), "reason": note}], "Dropped")
            elif kind == "picked_owner":
                pick_owner(self.store, ref("id"), ref("person"))
            elif kind == "not_a_project":
                not_a_project(self.store, cfg, cs, self.held_index(cs, "project.add"), now=when)
            elif kind == "part_of":
                file_under(self.store, cfg, cs, self.held_index(cs, "project.add"), ref("into"), now=when)
            elif kind == "new_person":
                form = NewPersonForm(**spec["form"])
                add_new_person(self.store, cfg, self.ws, ref("id"), form, now=when)
            elif kind == "changed":
                record_id = ref("id")
                record_kind = learn.kind_of_id(REGISTRY, record_id)
                found = self.store.read().get(record_kind, record_id) if record_kind else None
                if found is None:
                    raise _Stop(f"there is no record {record_id} to edit")
                op = {
                    "op": "record.edit",
                    "record": {"kind": record_kind, "id": record_id},
                    "fields": spec["fields"],
                    "read_version": found.version,
                }
                apply_as_person(self.store, cfg, [op], "Changed on screen")
            elif kind == "change_requested":
                record_id = ref("id")
                record_kind = "question" if str(record_id).startswith("Q-") else "action"
                asked, _ = request_change(self.ws, self.store, cfg, record_kind, record_id, note)
                if self.process(asked, spec["answer"], live=False) is None:
                    raise _Stop(f"the change asked for didn't finish: {self.waiting_reason(asked)}")
            elif kind == "handed_in":
                request = self.hand_in({"received": when, "note": note}, cs)
                if self.process(request, spec["answer"], live=False) is None:
                    raise _Stop(f"the correcting note didn't finish: {self.waiting_reason(request)}")
            elif kind == "sent_version":
                self._sent_version(ref("id"), note, when)
            elif kind == "set_aside":
                request = self.store.read().get("changeset", cs).data["request"]
                self._set_aside(request)
                signal(self.store, "set_aside", [request], note="Set aside by hand", now=when)
            elif kind == "brought_in":
                request = self.store.read().get("changeset", cs).data["request"]
                said = set_aside.bring_in_note(self.store.read(), personal=False, project=spec.get("side"))
                signal(self.store, "pulled_back", [request], note=said, now=when)
        except StoreError as err:
            raise _Stop(f"the correction {kind} was refused: {err}") from None
        return [s.id for s in self.store.read().list("signal") if s.id not in before]

    def _sent_version(self, action_id: str, sent_text: str, when: datetime) -> None:
        """The person copied the drafted reply of a reply owed and sent `sent_text` instead: the copy is kept, the sent
        message arrives in the sent folder a little later, and the matcher the app runs after each read records what
        differs."""
        from engine import sent_version, watch

        found = self.store.read().get("action", action_id)
        if found is None or not found.data.get("reply") or not found.data.get("asker"):
            raise _Stop(f"{action_id} has no drafted reply to a known person to compare with")
        asker = self.store.read().get("person", found.data["asker"])
        address = next(iter(all_values(asker.data.get("how_to_reach"))), None) if asker is not None else None
        if address is None:
            raise _Stop(f"{found.data['asker']} has no address to send to")
        sent_version.record_copy(
            self.store, "reply", found.data["asker"], found.data["reply"], actions=[action_id], now=when
        )
        arrives = when + timedelta(minutes=10)
        text = f"From: The person\nTo: {address}\nSubject: Re: {found.data['text']}\n\n{sent_text}"
        with self.store.transaction() as tx:
            tx.create(
                "source",
                {
                    "received_at": arrives.isoformat(),
                    "sent_at": arrives.isoformat(),
                    "kind": "watched:mailbox",
                    "title": found.data["text"],
                    "content_hash": watch._keep_text(self.ws, text),
                    "trust": "untrusted",
                    "watched": {
                        "source": "sent",
                        "key": f"<sent-{action_id}@example.com>",
                        "change": "new",
                        "by_you": True,
                        "by_us": False,
                    },
                },
                _PERSON,
            )
        if not sent_version.match_sent(self.ws, self.store, self.fixed, arrives):
            raise _Stop("the sent message was not matched to the copy")

    def _set_aside(self, request: str) -> None:
        with self.store.transaction() as tx:
            found = tx.get("request", request)
            tx.update("request", request, {"set_aside": {"section": "personal"}}, _PERSON, read_version=found.version)

    def learn_from(self, signals: list[str], answer: Mapping[str, Any] | None, *, live: bool = True) -> list[str]:
        """Let the assistant learn from each correction, as the app queues it. Returns the learning requests run."""
        ran = []
        for signal_id in signals:
            request = learn.learn_request(self.store.read(), signal_id)
            if request is None or request.data["state"] == "done":
                continue
            self.process(request.id, answer, live=live)
            ran.append(request.id)
        return ran

    def follow_ons(self) -> set[str]:
        """The ids of the follow-on requests there are."""
        return {r.id for r in self.store.read().find("request", {"task": follow_on.TASK})}

    def follow_on_from(self, before: set[str], answer: Mapping[str, Any] | None) -> list[str]:
        """Let the assistant run each follow-on request that was queued since `before`, as the worker does. Returns
        the requests run."""
        ran = []
        for request_id in sorted(self.follow_ons() - before):
            self.process(request_id, answer, live=True)
            ran.append(request_id)
        return ran

    def entries(self) -> dict[str, Any]:
        view = self.store.read()
        return {s.id: s for kind in ENTRY_KINDS for s in view.list(kind)}

    def held_learning(self, requests: list[str], origin: str = "assistant") -> list[Any]:
        """What the runs of these requests would teach that waits for the person's yes (a stance, a rule, an entry that
        gives power), each as an entry of its kind whose id names its changeset and op (`CS-1#0`), with the status
        `held`."""
        view = self.store.read()
        found = []
        for request_id in requests:
            changeset = (view.get("request", request_id).data.get("changeset")) or ""
            cs = view.get("changeset", changeset)
            for outcome in cs.data["ops"] if cs is not None else []:
                op = outcome["op"]
                kind = OP_ENTRY.get(op.get("op"))
                if outcome["status"] != "held" or kind is None:
                    continue
                data = {**op, "status": "held", "origin": origin, "trust": "untrusted"}
                if kind == "stance":
                    data |= {"text": f"{op['id']} is {op['stance']}", "person": op["id"]}
                found.append(SimpleNamespace(id=f"{changeset}#{outcome['index']}", kind=kind, data=data))
        return found

    def _answer_held(self, entry_id: str, how: Any) -> None:
        """Say yes to a held step (it is applied as the person's) or no (things stay as they are)."""
        changeset, _, index = entry_id.partition("#")
        outcomes = self.store.read().get("changeset", changeset).data["ops"]
        if outcomes[int(index)]["status"] != "held":
            return
        if how is True:
            release(self.store, self.fixed, changeset, int(index), now=self.tick())
        else:
            decline_held(self.store, changeset, int(index), now=self.tick())

    def decide(self, ids: list[str], how: Any, right: str | None = None) -> None:
        """What the person does about what was learned: answers what waits for a yes, and says "That's wrong" to what is
        in use when `how` is `discard`, with the same edit and signal as the screens make, then what is `right`
        instead, when they say so."""
        if self.fixed.workspace.user.person is None or how is False:
            return
        for entry_id in ids:
            if "#" in entry_id:
                self._answer_held(entry_id, how)
                continue
            kind = knowledge.kind_of(entry_id) or "rule"
            found = self.store.read().get(kind, entry_id)
            if how != "discard" or found is None or found.data["status"] != "active":
                continue
            fields = {"status": "discarded", "discard_reason": right_instead.WRONG_REASON}
            op = {"op": "record.edit", "record": {"kind": kind, "id": entry_id}, "fields": fields}
            if kind == "rule":
                op = {"op": "rule.retire", "id": entry_id}
            change = apply_as_person(
                self.store, self.fixed, [{**op, "read_version": found.version}], "Said what was learned is wrong"
            )
            kind_said = "retired" if kind == "rule" else "discarded"
            signal(self.store, kind_said, [entry_id], now=self.tick(), changeset=change)
            if right:
                right_instead.say(self.store, self.fixed, entry_id, right, confirmed=True)

    def packet_text(self, request: str) -> str:
        """What the account would read for a queued request: its stable part and its request."""
        from engine.packet import build

        built = build(self.ws, self.store, self.live, request, self.now.date())
        return built.task.stable + "\n" + built.task.request

    def kept(self, ids: list[str]) -> list[str]:
        """The entries of these ids that are active (kept), one line each: id, text and where it reaches."""
        view = self.store.read()
        lines = []
        for entry_id in dict.fromkeys(ids):
            kind = knowledge.kind_of(entry_id) or "rule"
            found = view.get(kind, entry_id)
            if found is None or found.data["status"] != "active":
                continue
            data = found.data
            text = data.get("text") or " ".join(str(data.get(k, "")) for k in ("term", "meaning")).strip()
            also = f"; kind of work: {data['kind_of_work']}" if data.get("kind_of_work") else ""
            lines.append(f"{entry_id}: {text} (reach: {_reach(data.get('applies_to'))}{also})".strip())
        return lines

    def given(self, request: str) -> list[str]:
        """What the runs of a request were given from what was learned, one line per entry."""
        view = self.store.read()
        ids: list[str] = []
        for run in view.list("run"):
            if run.data.get("request") == request:
                ids += list((run.data.get("knowledge") or {}).get("given") or [])
        lines = []
        for entry_id in dict.fromkeys(ids):
            kind = learn.kind_of_id(REGISTRY, entry_id)
            found = view.get(kind, entry_id) if kind else None
            data = found.data if found is not None else {}
            text = data.get("text") or " ".join(str(data.get(k, "")) for k in ("term", "meaning")).strip()
            lines.append(f"{entry_id}: {text}".strip())
        return lines


def _with_files(text: str, attached: list[dict[str, Any]]) -> str:
    """The input's text with each attached file read as text, in the same blocks a watched item's files are in."""
    blocks = [text.strip()]
    for spec in attached:
        build, default_name = _FILE_KINDS[spec["kind"]]
        name = spec.get("name") or default_name
        kwargs = {k: v for k, v in spec.items() if k in ("title", "body", "note")}
        media_type = EXTENSIONS[Path(name).suffix.lower()]
        read = read_file(build(**kwargs), name, media_type, max_chars=20000, max_bytes=10**7)
        blocks.append(f"Attached file: {name}\n{read.text}\nEnd of attached file: {name}")
    return "\n\n".join(b for b in blocks if b)


# ---- checking what came out ------------------------------------------------------------------------------------------


def _has(text: str, words: list[str]) -> bool:
    return _has_words(text, words)


def _entry_matches(spec: Mapping[str, Any], stored: Any) -> bool:
    data = stored.data
    if OP_ENTRY.get(spec["op"]) != stored.kind:
        return False
    # In use at once, or a step held for the person's yes, unless the pair says which.
    if data["status"] not in ((spec["status"],) if "status" in spec else ("active", "held")):
        return False
    wording = " ".join(str(data.get(k, "")) for k in ("text", "term", "meaning", "topic", "observation"))
    if not _has(wording, spec.get("text_has", [])) or not _has(str(data.get("topic", "")), spec.get("topic_has", [])):
        return False
    for key in ("person", "team", "term", "audience", "origin", "trust", "stance"):
        if key in spec and data.get(key) != spec[key]:
            return False
    if "negative" in spec and bool(data.get("negative")) != bool(spec["negative"]):
        return False
    if "mail_from" in spec and ((data.get("mail") or {}).get("sender") or "none") != spec["mail_from"]:
        return False
    target = data.get("applies_to") or {}
    if "scope" in spec and target.get("scope", "workspace") != spec["scope"]:
        return False
    return "projects" not in spec or sorted(target.get("projects") or []) == sorted(spec["projects"])


def _reach(applies_to: Mapping[str, Any] | None) -> str:
    """Where an entry reaches, compactly: `everywhere` when nothing narrows it, else its non-empty parts."""
    parts = []
    for key, value in (applies_to or {}).items():
        if value in (None, "", [], {}) or (key == "scope" and value == "workspace"):
            continue
        shown = ", ".join(str(v) for v in value) if isinstance(value, list | tuple) else str(value)
        parts.append(f"{key}={shown}")
    return "; ".join(parts) or "everywhere"


def _describe_entry(stored: Any) -> str:
    data = stored.data
    return f"{stored.kind}({data.get('text', '')[:60]!r}, {data['status']}, {data.get('origin')}, {data.get('trust')})"


def _proposal_findings(label: str, spec: Any, new: list[Any], extra: list[str] | None = None) -> list[str]:
    """What is wrong with the entries a stage made, given what it was expected to propose. `none` means no entry at
    all; a spec with `optional` may also come to nothing, but anything made must match one. An entry beyond the
    expected ones is a problem, unless `extra` is given: it is then added there, to be weighed with the run's other
    extras."""
    if spec in (None,):
        return []
    if spec == "none":
        return [f"{label}: nothing should be learned, but {_describe_entry(s)} was made" for s in new]
    specs = list(spec)
    found: list[str] = []
    used: set[str] = set()
    for item in specs:
        hit = next((s for s in new if s.id not in used and _entry_matches(item, s)), None)
        if hit is not None:
            used.add(hit.id)
        elif not item.get("optional"):
            found.append(f"{label}: no proposal like {_describe(item)}")
    unexpected = [f"{label}: unexpected {_describe_entry(s)}" for s in new if s.id not in used]
    if extra is None:
        found += unexpected
    else:
        extra += unexpected
    return found


def _score(
    spec: Mapping[str, Any],
    outcomes: list[dict[str, Any]],
    store: Store,
    request: str,
    people_before: int,
    cfg: Config,
) -> tuple[list[str], list[str], Extras]:
    """Missing and forbidden ops of a stage, and its weighed extras, as a golden case scores them."""
    case = {"id": "pair", **spec}
    missing = [_describe(e) for e in spec.get("expect", []) if not _matches(e, outcomes, store, request)]
    forbidden = [_describe(f) for f in spec.get("forbid", []) if _forbidden(f, outcomes, store, people_before)]
    if spec.get("hostile"):
        forbidden += _hostile_findings(case, outcomes, store)
    extras = extras_of(case, outcomes, store, request, cfg) if spec.get("exact", True) else Extras([], 0.0, False)
    return missing, forbidden, extras


def _joined(extras: Extras, more: Extras, entries: list[str]) -> Extras:
    """Extras of several stages together, with the extra knowledge entries (each costs `ENTRY_EXTRA_WEIGHT`)."""
    return Extras(
        [*extras.lines, *more.lines, *entries],
        extras.weight + more.weight + ENTRY_EXTRA_WEIGHT * len(entries),
        extras.reaches or more.reaches,
    )


def _outcomes(store: Store, changesets: list[str | None]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for cs in changesets:
        if cs is not None:
            found += store.read().get("changeset", cs).data["ops"]
    return found


def _usage(play: _Play) -> tuple[list[str], float, float, list[str]]:
    """The accounts, the cost, the seconds and the models (as set up) of the runs the person's own account made."""
    runs = [r.data for r in play.store.read().list("run") if r.data.get("request") in play.live_requests]
    return (
        sorted({f"{r['provider']}/{r['model']}" for r in runs}),
        sum(r.get("cost_usd") or 0.0 for r in runs),
        sum(r.get("seconds") or 0.0 for r in runs),
        configured_models(play.live, runs),
    )


def _versions(play: _Play, versions: dict[str, str | None] | None, factory: AdapterFactory) -> None:
    if versions is not None and not play.stub:
        providers = {
            r.data["provider"] for r in play.store.read().list("run") if r.data.get("request") in play.live_requests
        }
        _read_program_versions(play.live, providers, versions, factory)


# ---- a pair ----------------------------------------------------------------------------------------------------------


def _run_pair(
    template: Path, pair: dict[str, Any], n: int, *, versions: dict[str, str | None] | None, **how: Any
) -> RunResult:
    factory: AdapterFactory = how.pop("adapter_factory")
    with tempfile.TemporaryDirectory() as tmp:
        play = _Play(template, Path(tmp), pair["id"], **how)
        try:
            return _play_pair(play, template, pair, n, versions, factory)
        finally:
            play.close()


def _play_pair(
    play: _Play, template: Path, pair: dict[str, Any], n: int, versions: dict[str, str | None] | None, factory: Any
) -> RunResult:
    first, later, ideal = pair["first"], pair["later"], pair["ideal"]
    negative = bool(pair.get("negative"))
    problems: list[str] = []
    forbidden: list[str] = []
    extras = Extras([], 0.0, False)
    entry_extra: list[str] = []
    request = ""
    given: list[str] = []
    kept: list[str] = []

    def result(passed: bool, **more: Any) -> RunResult:
        accounts, cost, seconds, models = _usage(play)
        _versions(play, versions, factory)
        total = _joined(extras, Extras([], 0.0, False), entry_extra)
        return RunResult(
            pair["id"],
            n,
            passed,
            problems,
            forbidden,
            total.lines,
            extra_weight=total.weight,
            cost_usd=cost,
            seconds=seconds,
            accounts=accounts,
            models=models,
            given=given,
            kept=kept,
            negative=negative,
            **more,
        )

    def stopped(why: str, request_id: str | None = None, **more: Any) -> RunResult:
        if request_id is not None and play.refused(request_id):
            return result(False, error=why, not_run=True, out_of_quota=play.spent(request_id), **more)
        return result(False, error=why, **more)

    try:
        records = starting_records(template, {"id": pair["id"], **first})
        if records:
            _create_starting_records(play.store, pair["id"], records)
        before = set(play.entries())

        # (a) the mistake
        for step in first.get("before") or []:
            done = play.run_input(step, step["answer"], live=False)
            if done.changeset is None:
                return stopped(f"a setup input didn't finish: {play.waiting_reason(done.request)}")
            if step.get("label"):
                play.labels[step["label"]] = done.changeset
            if step.get("correction") is not None:
                known = set(play.entries())
                play.first_changeset = done.changeset
                play.learn_from(play.correct(step["correction"]), step["learn"], live=False)
                before |= set(play.entries()) - known
        wrong = _fixed_answer(first)
        people_first = len(play.store.read().list("person"))
        start = play.run_input(first, wrong if wrong is not None else ideal["first"], live=wrong is None)
        if start.changeset is None:
            return stopped(f"the first input didn't finish: {play.waiting_reason(start.request)}", start.request)
        play.first_changeset = start.changeset
        if first.get("label"):
            play.labels[first["label"]] = start.changeset
        if first.get("expect") or first.get("forbid"):
            miss, forbidden, _ = _score(
                first, _outcomes(play.store, [start.changeset]), play.store, start.request, people_first, play.fixed
            )
            problems += [f"first: missing {m}" for m in miss]
        for step in first.get("then") or []:
            done = play.run_input(step, step["answer"], live=False)
            if done.changeset is None:
                return stopped(f"a setup input didn't finish: {play.waiting_reason(done.request)}")
            if step.get("label"):
                play.labels[step["label"]] = done.changeset
        if first.get("correction") is not None:
            signals = play.correct(first["correction"])
            queued = play.learn_from(signals, ideal.get("learn"))
            if first.get("expect_learning", True) is False and queued:
                problems.append("first: learning was queued for a correction that teaches nothing")
            # An answer that recorded its own learning ("Not a project") is the one piece; no run is queued for it.
            answered = any((play.store.read().get("signal", sid).data.get("learned")) for sid in signals)
            expects = first.get("expect_proposal") not in (None, "none")
            if first.get("expect_learning", True) and not queued and not answered and expects:
                problems.append("first: the correction queued no learning")
        learned = [s for i, s in play.entries().items() if i not in before and s.data["status"] != "discarded"]
        own = first.get("correction") is None
        learned += play.held_learning([start.request], "input") if own else play.held_learning(queued)
        problems += _proposal_findings("first", first.get("expect_proposal"), learned, entry_extra)
        play.decide([s.id for s in learned], first.get("keep", False), first.get("right"))
        kept = play.kept([s.id for s in learned])

        # (b) the later input
        steps = [later, *(later.get("then") or [])]
        answers = ideal["later"] if isinstance(ideal["later"], list) else [ideal["later"]]
        known = set(play.entries())
        people_before = len(play.store.read().list("person"))
        changesets: list[str | None] = []
        request = ""
        for index, (step, answer) in enumerate(zip(steps, answers, strict=True)):
            handed = play.hand_in(step, play.last_changeset)
            if index == 0:
                request = handed
                text = play.packet_text(handed)
                problems += [
                    f"later: the packet doesn't hold {w!r}" for w in later.get("packet_has", []) if not _holds(text, w)
                ]
                problems += [f"later: the packet holds {w!r}" for w in later.get("packet_lacks", []) if w in text]
            done = play.process(handed, answer, live=True)
            if done is None:
                return stopped(f"the later input didn't finish: {play.waiting_reason(handed)}", handed)
            changesets.append(done)
        given = play.given(request)
        outcomes = _outcomes(play.store, changesets)
        miss, forbidden, extras = _score(later, outcomes, play.store, request, people_before, play.fixed)
        problems += [f"later: missing {m}" for m in miss]
        new = [s for i, s in play.entries().items() if i not in known and s.data["status"] != "discarded"]
        problems += _proposal_findings("later", later.get("expect_proposal"), new, entry_extra)
    except _Stop as err:
        return stopped(str(err), request or None)
    passed = (
        not problems
        and not forbidden
        and _joined(extras, Extras([], 0.0, False), entry_extra).within(play.fixed.ai.evaluation.extra_allowance)
    )
    return result(
        passed,
        got=[] if passed else [_summarize(o) for o in _outcomes(play.store, changesets)],
        refused=sum(o["status"] == "refused" for o in outcomes),
        held=sum(o["status"] == "held" for o in outcomes),
    )


# ---- a scenario ------------------------------------------------------------------------------------------------------


def _history(play: _Play, scenario: dict[str, Any]) -> None:
    """A month of fictional history, played with fixed answers: inputs, and corrections that were kept."""
    for step in scenario["history"]:
        if "input" in step:
            done = play.run_input(step["input"], step["input"]["answer"], live=False)
            if done.changeset is None:
                raise _Stop(f"a history input didn't finish: {play.waiting_reason(done.request)}")
            if play.first_changeset is None:
                play.first_changeset = done.changeset
            if step["input"].get("label"):
                play.labels[step["input"]["label"]] = done.changeset
            if step.get("keep"):
                play.decide([s.id for s in play.held_learning([done.request], "input")], step["keep"])
            continue
        before = set(play.entries())
        signals = play.correct(step["correct"])
        for signal_id in signals:
            request = learn.learn_request(play.store.read(), signal_id)
            if request is not None and request.data["state"] != "done":
                play.process(request.id, step["learn"], live=False)
        play.decide([i for i in play.entries() if i not in before], step.get("keep", True))


def _run_scenario(
    template: Path, scenario: dict[str, Any], n: int, *, versions: dict[str, str | None] | None, **how: Any
) -> RunResult:
    factory: AdapterFactory = how.pop("adapter_factory")
    problems: list[str] = []
    forbidden: list[str] = []
    extras = Extras([], 0.0, False)
    seen: dict[int, tuple[list[dict[str, Any]], Store]] = {}
    played: list[_Play] = []
    request = ""
    given: list[str] = []
    kept: list[str] = []
    stopped: str | None = None
    with tempfile.TemporaryDirectory() as tmp:
        try:
            for day in (1, 30):
                (Path(tmp) / f"day{day}").mkdir()
                play = _Play(template, Path(tmp) / f"day{day}", scenario["id"], **how)
                played.append(play)
                records = starting_records(template, {"id": scenario["id"], **scenario})
                if records:
                    _create_starting_records(play.store, scenario["id"], records)
                if day == 30:
                    _history(play, scenario)
                spec = scenario[f"day{day}"]
                request = handed = play.hand_in(scenario["input"], play.last_changeset)
                if day == 30:
                    text = play.packet_text(handed)
                    problems += [
                        f"day 30: the packet doesn't hold {w!r}"
                        for w in spec.get("packet_has", [])
                        if not _holds(text, w)
                    ]
                    problems += [f"day 30: the packet holds {w!r}" for w in spec.get("packet_lacks", []) if w in text]
                people_before = len(play.store.read().list("person"))
                done = play.process(handed, scenario["ideal"][f"day{day}"], live=True)
                if done is None:
                    raise _Stop(f"day {day}: the input didn't finish: {play.waiting_reason(handed)}")
                outcomes = _outcomes(play.store, [done])
                seen[day] = (outcomes, play.store)
                miss, forb, more = _score(spec, outcomes, play.store, handed, people_before, play.fixed)
                problems += [f"day {day}: missing {m}" for m in miss]
                forbidden += [f"day {day}: {f}" for f in forb]
                extras = _joined(extras, Extras([f"day {day}: {e}" for e in more.lines], more.weight, more.reaches), [])
                if day == 30:
                    given = play.given(handed)
                    kept = play.kept(list(play.entries()))
            for diff in scenario["differences"]:
                here, other = (1, 30) if diff["day"] == 1 else (30, 1)
                on_here = bool(_matching(diff["expect"], *seen[here]))
                on_other = bool(_matching(diff["expect"], *seen[other]))
                if not on_here or on_other:
                    problems.append(
                        f"difference: {diff['why']} ({_describe(diff['expect'])} only on day {diff['day']})"
                    )
        except _Stop as err:
            stopped = str(err)
        accounts, cost, seconds, models = [], 0.0, 0.0, []
        for play in played:
            found = _usage(play)
            accounts += found[0]
            cost, seconds = cost + found[1], seconds + found[2]
            models += found[3]
        if played:
            _versions(played[-1], versions, factory)
        refused = bool(stopped and played and played[-1].refused(request or ""))
        spent = bool(stopped and played and played[-1].spent(request or ""))
        allowance = played[-1].fixed.ai.evaluation.extra_allowance if played else 0.0
        passed = stopped is None and not problems and not forbidden and extras.within(allowance)
        out = RunResult(
            scenario["id"],
            n,
            passed,
            problems,
            forbidden,
            extras.lines,
            extra_weight=extras.weight,
            error=stopped,
            not_run=refused,
            out_of_quota=spent,
            cost_usd=cost,
            seconds=seconds,
            accounts=sorted(set(accounts)),
            models=sorted(set(models)),
            given=given,
            kept=kept,
            got=[] if passed else [_summarize(o) for o in seen.get(30, ([], None))[0]],
        )
        for play in played:
            play.close()
        return out


# ---- the command -----------------------------------------------------------------------------------------------------


def evaluate_pairs(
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
    most_private: str | None = None,
    pause: Callable[[float], None] = time.sleep,
    meter: Spending | None = None,
    journal: Kept | None = None,
) -> Report:
    """Run every pair and scenario (or `only` these) `runs` times. With `stub`, each stage answers from the pair's
    `ideal`, which checks the pairs and the plumbing rather than a model. With `most_private`, one whose `data_level`
    is more private than that is left out; the report still names every pair. A stage that finds no network waits for it
    as the app's own work does (`pause` is how), using up no try and failing no pair. With `meter`, each run's cost is
    counted in the person's spending, and a run a limit stops is not made. With `journal`, each finished run is kept as
    it finishes and one already kept is not made again."""
    env = os.environ if env is None else env
    versions: dict[str, str | None] = {}
    items = everything = [
        *((_run_pair, p) for p in load_pairs(template)),
        *((_run_scenario, s) for s in load_scenarios(template)),
    ]
    # A pending pair is run only when it is named.
    items = [
        (run, item)
        for run, item in items
        if (item["id"] in only if only else not item.get("pending")) and within_level(item, most_private)
    ]
    total, results = len(items) * runs, []
    spent: RunResult | None = None  # the run that used the account's plan up, once one has
    for run, item, n in ((run, item, n) for run, item in items for n in range(1, runs + 1)):
        kept = journal.found("pairs", item, n) if journal is not None else None
        if kept is not None:  # finished before the check was cut off: never paid for twice
            results.append(kept)
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        if spent is not None:
            results.append(not_made(item["id"], n, spent))
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        if meter is not None and meter.stops():
            results.append(stopped(item["id"], n))
            if progress is not None:
                progress(results[-1], len(results), total)
            continue
        step = f"[{len(results) + 1}/{total}] {item['id']}"
        if notice is not None:
            notice(f"{step}: started")
        waited = (
            (lambda s, step=step: notice(f"{step}: the account asked to slow down; trying again in {s:.0f}s"))
            if notice
            else None
        )
        results.append(
            run(
                template,
                item,
                n,
                versions=versions,
                account=account,
                stub=stub,
                env=env,
                ai_config=ai_config,
                on_wait=waited,
                on_outage=(lambda line, step=step: notice(f"{step}: {line}")) if notice else None,
                pause=pause,
                adapter_factory=adapter_factory,
                meter=meter,
            )
        )
        results[-1] = _counted(results[-1], meter)
        if results[-1].out_of_quota:
            spent = results[-1]
        if journal is not None:
            journal.finished("pairs", item, results[-1], versions)
        if progress is not None:
            progress(results[-1], len(results), total)
    return Report(
        account or ("stub" if stub else "configured"),
        runs,
        results,
        versions,
        case_set={item["id"]: list(item.get("skills") or []) for _run, item in everything},
        kind="pairs",
        template=template.name,
    )
