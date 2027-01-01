"""Processing a request: build the packet, call the AI, read and check its answer, send problems back for a fix round,
then apply (design 6.6, 6.7). One input per call."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from pydantic import ValidationError

from engine import (
    action_work,
    answer_effect,
    area_offers,
    booking_entries,
    cite_places,
    common_words,
    content_log,
    delivery_arrival,
    document_author,
    entry_same,
    facts_tidy,
    follow_on,
    guess_fit,
    learn,
    new_terms,
    offer_mail,
    order_numbers,
    pack_tiers,
    person_look,
    provenance,
    quality,
    read_image,
    redo,
    reversal,
    side_needed,
    submission,
    transcribe,
    week_ahead,
    week_goals,
)
from engine import search as workspace_search
from engine.ai import pricing, spending
from engine.ai.pauses import when_text
from engine.ai.router import (
    LEVELS,
    AccountPaused,
    BudgetReached,
    IdentityHeld,
    Independence,
    NetworkOffline,
    NoProvider,
    Router,
    choices,
    escalation_tier,
    no_account_for,
    route,
    unserved,
)
from engine.ai.task import (
    CERTIFICATE_ADVICE,
    CERTIFICATE_PLAIN,
    NO_ALLOWED_MODEL_ADVICE,
    NO_ALLOWED_MODEL_PLAIN,
    TOO_LONG_PLAIN,
    UNSUPPORTED_ADVICE,
    UNSUPPORTED_PLAIN,
    AiError,
    AiTask,
    provider_reason,
)
from engine.applier import (
    ChangeFailed,
    Context,
    Inputs,
    Problem,
    _standing,
    apply_changeset,
    asks_judgment,
    check,
    feedback,
    moved_with,
    needs_another_round,
    needs_escalation,
    own_note_text,
    still_netted,
    undo_in,
)
from engine.cleaning import quoted_messages
from engine.config import Config
from engine.language_words import language_words
from engine.learning import offered_ops, request_learns
from engine.moments import localize_ops
from engine.money import usd
from engine.names import People
from engine.new_refs import referenced
from engine.ops import CHANGESET, OP_MODELS, ChangesetIn, WouldChange, gives_who, overwritten_by
from engine.packet import PacketRefused, build, target_of
from engine.packet_helpers import build_packet
from engine.plain_text import is_data
from engine.projects import budget_problem
from engine.rule_use import record_applied, record_named
from engine.storage import ConflictError, Store, StoreError, WriteContext
from engine.storage.store import Stored, Tx
from engine.tasks import settings as task_settings
from engine.text_shape import error_problem
from engine.today import zone
from engine.workspace import Workspace

log = logging.getLogger(__name__)

_ENGINE = WriteContext(actor="engine", trust="trusted", op="request.state")


class Unreadable(Exception):
    pass


#: A quoted string of JSON (to the end of the text when nothing closes it), or a comma before a closing bracket.
_STRING_OR_COMMA = re.compile(r'("(?:[^"\\]|\\.)*+(?:"|\Z|\\\Z))|,\s*+([}\]])', re.S)
#: A code fence that opens straight onto a JSON object.
_FENCED_OBJECT = re.compile(r"```(?:json)?\s*+(?=\{)")


def _no_trailing_commas(body: str) -> str:
    """The text without the commas that stand before a closing bracket; what is inside a quoted string is untouched."""
    return _STRING_OR_COMMA.sub(lambda m: m.group(1) or m.group(2), body)


def _json_object(text: str) -> object:
    """The JSON object in model output. The text is read as it was written first, from its first brace; only when that
    fails is the usual damage repaired: a comma before a closing bracket, then prose with a brace in it ahead of a
    fenced object. What a quoted string holds (a code fence, a comma and a bracket) is never changed."""
    body = text.strip()
    start = body.find("{")
    if start == -1 or body.rfind("}") <= start:
        raise Unreadable("the answer has no JSON object in it")
    fence = _FENCED_OBJECT.search(body)
    starts = [start] + ([fence.end()] if fence is not None and fence.end() != start else [])
    decoder = json.JSONDecoder()
    broken: json.JSONDecodeError | None = None
    for at in starts:
        for read in (body[at:], _no_trailing_commas(body[at:])):
            try:
                data, end = decoder.raw_decode(read)
            except json.JSONDecodeError as err:
                broken = broken or err
                continue
            rest = read[end:]
            if fence is not None and fence.end() == at and rest.lstrip().startswith("```"):
                return data  # a fence wraps the object: what stands after the fence is a remark
            _refuse_a_second_object(decoder, rest)
            return data
    assert broken is not None
    raise Unreadable(f"the JSON is broken ({broken.msg} at character {broken.pos})") from None


def _refuse_a_second_object(decoder: json.JSONDecoder, rest: str) -> None:
    """Text after the object (a remark, a brace in it) is left out; a second object is refused, never dropped, since it
    may hold ops the answer meant."""
    for at in (index for index, char in enumerate(rest) if char == "{"):
        try:
            second, _ = decoder.raw_decode(rest[at:])
        except json.JSONDecodeError:
            continue
        if isinstance(second, dict):
            raise Unreadable("the answer has more than one JSON object; put every op in one object")


def parse(text: str, op_models: dict | None = None, greetings: Iterable[str] = ()) -> ChangesetIn:
    """Read a changeset from model output. `greetings` are the words a message opens with ("Hi")."""
    data = _json_object(text)
    models = op_models if op_models is not None else OP_MODELS
    if isinstance(data, dict) and "ops" not in data and isinstance(data.get("op"), str):
        # The answer is one op by itself, with no list around it: it is read as that op, and checked like any other,
        # never as an answer that holds nothing.
        data = {"ops": [data]}
    if isinstance(data, dict):
        # Only the summary, the topic, the ops, the ask flag and the lists of what it applied (and where only by a
        # kind of work), what it lacked and what it left out on purpose mean anything at the top; a model's extra
        # remarks are left out.
        data = {
            key: value
            for key, value in data.items()
            if key in ("summary", "topic", "ops", "ask", "applied", "by_kind", "missing", "omitted")
        }
    _drop_unused_evidence(data, models)
    _drop_unreadable_would_change(data)
    _name_who_is_greeted(data, greetings)
    try:
        return CHANGESET.validate_python(data, context={"op_models": op_models} if op_models is not None else None)
    except ValidationError as err:
        first = err.errors()[:5]
        detail = "; ".join(_describe_error(e, data, models) for e in first)
        raise Unreadable(f"the JSON doesn't match the op reference ({detail})") from None


def _drop_unreadable_would_change(data: object) -> None:
    """A question's `would_change` is optional to read. One that can't be read is left out and the question is kept,
    so a whole answer is never lost over it; the question is then returned by the check that asks for one."""
    ops = data.get("ops") if isinstance(data, dict) else None
    for index, op in enumerate(ops if isinstance(ops, list) else []):
        if not (isinstance(op, dict) and op.get("op") == "question.add" and op.get("would_change") is not None):
            continue
        try:
            WouldChange.model_validate(op["would_change"])
        except ValidationError as err:
            del op["would_change"]
            log.warning(
                "op %d (question.add): would_change left out, the rest of the op kept (%s)",
                index,
                err.errors()[0]["msg"].removeprefix("Value error, "),
            )


def _name_who_is_greeted(data: object, greetings: Iterable[str]) -> None:
    """A drafted message whose one recipient says neither who nor where is for whoever its first line greets: that name
    is read as someone to identify, and is called out, so the person looks at who it goes to before their yes. A draft
    that greets nobody is left as it is, and goes back."""
    ops = data.get("ops") if isinstance(data, dict) else None
    for op in ops if isinstance(ops, list) else []:
        target = op.get("target") if isinstance(op, dict) and op.get("op") == "act.draft" else None
        entries = target.get("recipients") if isinstance(target, dict) else None
        parts = op.get("parts") if isinstance(target, dict) else None
        if not (isinstance(entries, list) and len(entries) == 1 and isinstance(parts, dict)):
            continue
        entry = entries[0]
        if not isinstance(entry, dict) or any(v for k, v in entry.items() if k not in _SAYS_NOT_WHO):
            continue
        if gives_who(entry.get("from_text")):
            continue
        opens = "|".join(sorted(map(re.escape, greetings), key=len, reverse=True))
        first = re.match(rf"\s*(?:(?i:{opens})\s+)([^\W\d_][\w.'’ -]{{0,60}}?)\s*[,!:\n]", str(parts.get("body") or ""))
        if opens and first and not first.group(1)[0].islower() and len(first.group(1).split()) <= 5:
            entry.update(person=first.group(1), called_out=True, from_text=False)


#: What a recipient can say without saying who or where they are.
_SAYS_NOT_WHO = ("role", "kind", "called_out", "from_text")


def _drop_unused_evidence(data: object, models: dict) -> None:
    """Models often attach evidence to every op. On an op that takes none it carries no claim, so it is left out."""
    ops = data.get("ops") if isinstance(data, dict) else None
    for op in ops if isinstance(ops, list) else []:
        model = models.get(op.get("op")) if isinstance(op, dict) else None
        if model is not None and "evidence" in op and "evidence" not in model.model_fields:
            del op["evidence"]


def _describe_error(error: dict, data: object, models: dict) -> str:
    """One validation error in words the assistant can act on: for an unknown field, name the fields the op takes."""
    where = ".".join(map(str, error["loc"]))
    if error["type"] == "extra_forbidden" and error["loc"] and error["loc"][0] == "ops":
        key = error["loc"][-1]
        ops = data.get("ops", []) if isinstance(data, dict) else []
        for index, op in enumerate(ops):
            model = models.get(op.get("op")) if isinstance(op, dict) else None
            if model is not None and key in op and key not in model.model_fields:
                fields = ", ".join(name for name in model.model_fields if name != "group")
                return f"op {index} ({op['op']}) has a field {key!r} it doesn't take; it takes: {fields}"
    message = error["msg"].removeprefix("Value error, ")
    if error["loc"] and error["loc"][0] == "ops" and not (len(error["loc"]) > 1 and isinstance(error["loc"][1], int)):
        # The op union reports no index, so the op it means is found by checking each op on its own.
        ops = data.get("ops") if isinstance(data, dict) else None
        for index, op in enumerate(ops if isinstance(ops, list) else []):
            model = models.get(op.get("op")) if isinstance(op, dict) else None
            if model is None:
                continue
            try:
                model.model_validate(op)
            except ValidationError as own:
                if any(e["msg"] == error["msg"] for e in own.errors()):
                    rest = ".".join(map(str, error["loc"][1:]))
                    return error_problem(error, f"op {index} ({op['op']})") or (
                        f"op {index} ({op['op']}){': ' + rest if rest else ''}: {message}"
                    )
    return error_problem(error) or f"{where}: {message}"


def hidden_words(cfg: Config) -> list[str]:
    words = list(cfg.language.never_shown)
    for provider in cfg.ai.providers.values():
        words += [m for m in provider.models.values() if m and m not in ("scripted", "default")]
    return words


class _Step:
    """What one `process` call spends its time on: building the packet, the assistant's answer, the screens' turn
    (`before_in_app`, asked for after each answer) and the rest, which is the work in the app."""

    def __init__(self, before_in_app: Callable[[], None] | None):
        self.before_in_app = before_in_app
        self.task: str | None = None
        self.build = self.answer = self.waited = 0.0
        #: What is written once a call has reached an account, for work that waited for the network: nothing is written
        #: while it still finds none.
        self.on_reached: Callable[[], object] | None = None

    def reached(self) -> None:
        """A call reached an account: the network is there."""
        write, self.on_reached = self.on_reached, None
        if write is not None:
            write()

    def answered(self, seconds: float) -> None:
        """The assistant's answer (or its failure) is in: what follows is work in the app, which waits for its turn."""
        self.answer += seconds
        if self.before_in_app is not None:
            began = time.monotonic()
            try:
                self.before_in_app()
            finally:
                self.waited += time.monotonic() - began


def process(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    *,
    now: datetime | None = None,
    started: Callable[[], None] | None = None,
    pool: Any = None,
    before_in_app: Callable[[], None] | None = None,
    timings: dict[str, Any] | None = None,
) -> str | None:
    """Run one queued request through the assistant. Returns the changeset id, or None if it needs the PM. `started`
    is called once the request is marked running, so a caller can tell the screens the assistant is at work. `pool`,
    when given, builds the packet in a helper process (read-only); every write stays here. `before_in_app`, when
    given, is called after each answer of the assistant and before the checks and the apply that follow it, so a
    caller can let the screens go first there instead of before the whole step. `timings`, when given, is filled with
    the task kind and the seconds spent building, waiting for the answer, waiting for the screens and working in the
    app."""
    step = _Step(before_in_app)
    began = time.monotonic()
    try:
        return _process(ws, store, cfg, router, request_id, step, now=now, started=started, pool=pool)
    finally:
        if timings is not None:
            total = time.monotonic() - began
            timings.clear()
            timings.update(
                task=step.task,
                build_seconds=round(step.build, 4),
                answer_seconds=round(step.answer, 4),
                waited_seconds=round(step.waited, 4),
                in_app_seconds=round(max(total - step.build - step.answer - step.waited, 0.0), 4),
            )


def _process(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    step: _Step,
    *,
    now: datetime | None,
    started: Callable[[], None] | None,
    pool: Any,
) -> str | None:
    now = now or datetime.now(UTC)
    req = store.read().get("request", request_id)
    if req is None:
        raise KeyError(request_id)
    step.task = req.data["task"]
    if req.data.get("superseded_by") or req.data["state"] in ("done", "review"):
        return None  # a try is only run while its request is open: not applied, finished or replaced
    if learn.is_learning(req.data["task"]) and (why := learn.skip_reason(store, cfg, req.data)) is not None:
        learn.close(store, request_id, why)  # nothing to learn from any more: no packet, no estimate, no call
        return None
    if req.data["task"] == follow_on.TASK and (why := follow_on.skip_reason(store, cfg, req.data)) is not None:
        follow_on.close(store, request_id, why)  # the move is gone or stands no more: no packet, no estimate, no call
        return None
    if req.data["task"] == guess_fit.TASK and (why := guess_fit.skip_reason(store, cfg, req.data)) is not None:
        guess_fit.close(store, request_id, why)  # no to-do left to check: no packet, no estimate, no call
        return None
    if (
        req.data["task"] == person_look.TASK
        and (why := person_look.skip_reason(store, cfg, req.data, request_id)) is not None
    ):
        person_look.close(store, request_id, why)  # nothing to look at any more: no packet, no estimate, no call
        return None
    if (
        req.data["task"] == week_ahead.TASK
        and (why := week_ahead.skip_reason(ws, store, cfg, req.data, now)) is not None
    ):
        week_ahead.close(store, request_id, why)  # nothing falls in the week any more: no packet, no estimate, no call
        return None
    if req.data["task"] == week_goals.TASK and (why := week_goals.skip_reason(store, cfg, req.data, now)) is not None:
        week_goals.close(store, request_id, why)  # nothing is due any more: no packet, no estimate, no call
        return None
    if req.data["task"] == area_offers.TASK and (why := area_offers.skip_reason(store, cfg, req.data)) is not None:
        area_offers.close(store, request_id, why)  # nothing is left to read: no packet, no estimate, no call
        return None
    if req.data["task"] == facts_tidy.TASK and (why := facts_tidy.skip_reason(store, cfg, req.data)) is not None:
        facts_tidy.close(store, request_id, why)  # no repeats are left to look at: no packet, no estimate, no call
        return None
    if req.data.get("approval") == "required":
        from engine.stages import wording

        return needs_you(store, request_id, wording(cfg, "waiting"))
    if req.data["task"] == transcribe.TASK:
        # A voice note: its own estimate, go and call, and its words go on as the person's own note.
        return transcribe.process(ws, store, cfg, router, request_id, now=now, started=started)
    if req.data["task"] == read_image.TASK:
        # A picture: its estimate, go and call, and its reading goes on as outside material.
        return read_image.process(ws, store, cfg, router, request_id, now=now, started=started)
    if not person_is_set(store, cfg):
        # Nothing is estimated or asked before the person is named: the assistant's work needs someone to address.
        return needs_you(store, request_id, SAY_WHO_FIRST, cause={"kind": "no_person"})
    before = req.data.get("cause") or {}
    offline_since = before.get("since") if before.get("kind") == "offline" else None
    attempts_before = req.data["attempts"]  # a run that did no work gives this back: it was no attempt

    def begin() -> bool:
        attempts = attempts_before + (0 if req.data.get("held_answer") else 1)
        if not take_up(store, request_id, attempts=attempts):
            return False
        if started is not None:
            started()
        return True

    step.on_reached = None
    if is_waiting_for_network(req.data) and not req.data.get("held_answer"):
        # It goes on saying that it waits, since when, until a call reaches an account: a look that finds no network
        # again changes nothing and writes nothing.
        step.on_reached = begin
    elif not begin():
        return None  # removed or replaced since it was read: nothing is built, asked or counted

    # The versions are held from before the packet, so an edit meanwhile is never taken as seen; only the records the
    # packet names are looked up in them, once it is built. Today in the person's time zone, as the received date
    # beside it is, so the two never disagree by a day.
    today = now.astimezone(zone(cfg)).date()
    built = time.monotonic()
    try:
        if pool is None:
            packet, packet_reads = build_packet(ws, store, cfg, request_id, today)
        else:
            packet, packet_reads = pool.build(
                request_id,
                today,
                None,
                lambda: build_packet(ws, store, cfg, request_id, today),
                cfg,
                {n: st.reason or "" for n, st in store.plugins.status.items() if st.state == "disabled"},
            )
    except PacketRefused as err:
        # An add-on a helper turned off while it built is turned off here, where the person's screens read it.
        for plugin, reason in (getattr(err, "turned_off", None) or {}).items():
            if store.plugins.active(plugin):
                store.plugins.disable(plugin, reason)
        step.build = time.monotonic() - built
        if req.data["task"] == facts_tidy.TASK:  # nothing is left to compare once the facts read as this side sees them
            facts_tidy.close(store, request_id, facts_tidy.GONE)
            return None
        return needs_you(store, request_id, str(err))
    step.build = time.monotonic() - built
    if req.data["task"] == week_ahead.TASK:
        week_ahead.keep_held(store, request_id, packet)  # the reading is checked against the lines this packet held
    if packet.too_long:
        return needs_you(store, request_id, too_long_text(store, cfg, req.data, len(packet.cleaned.text)))
    if packet.read_part is not None:
        # A watched item past the largest input was read in part: the request keeps how much, for the lines that say so.
        part = packet.read_part
        missed = {"older": part.older, "middle": part.middle, "files": list(part.files)}
        _set(store, request_id, read_part={"read": part.read, "of": part.of}, read_missed=missed)
    # Work the PM didn't start (stage tasks, plugin requests, outside inputs) carries no words from the PM, so nothing
    # in it is trusted.
    # A guess-fit run reads only the person's own lesson and their to-do, so what it decides is theirs to apply.
    scheduled = req.data["origin"] != "pm" and req.data["task"] != guess_fit.TASK
    # An input is outside content unless its saved source is marked as the person's own words.
    saved = store.read().get("source", req.data["source"]) if req.data.get("source") else None
    outside = bool(req.data.get("source")) and (saved is None or saved.data["trust"] != "trusted")
    trust = "untrusted" if outside or scheduled or packet.untrusted_material else "trusted"
    inputs = Inputs(
        request_id,
        req.data.get("source"),
        packet.raw_input,
        packet.note,
        trust,
        cites=packet.cites,
        parts=packet.pointed.texts() if packet.pointed is not None else (),
        places=packet.places,
        found=packet.found,
    )
    allowed = provenance.offered_ops(
        store, cfg, req.data, req.data["task"], store.plugins.task_kind(req.data["task"]).ops
    )
    learns = request_learns(store, req.data)
    if packet.provenance is not None:
        _set(store, request_id, provenance=_with_record_level(store, req.data, packet.provenance.as_dict()))
    if packet.pointed is not None and packet.pointed.any:
        # What this run read of what the person pointed at, and what it couldn't, as it stands when the work runs.
        _set(store, request_id, pointed=packet.pointed.as_record())
    if req.data["task"] == "notes":
        # The ops offered follow the most private of the level the packet carries and the request's own, never lower.
        own = _data_level(store, req.data)
        carried = packet.data_level or own
        level_for_ops = carried if LEVELS.index(carried) > LEVELS.index(own) else own
        allowed = offered_ops(ops_for_level(store, allowed, level_for_ops), learns)
    people = People.for_input(
        store,
        cfg,
        request_id,
        packet.raw_input if req.data.get("source") else "",
        learns=learns,
    )
    ctx = Context(store, cfg, people, allowed, inputs, hidden_words(cfg), searched=False)
    ctx.reads = packet_reads

    previous_ops = _previous_ops(store, req.data.get("previous"))
    level = _data_level(store, req.data)
    if packet.data_level and LEVELS.index(packet.data_level) > LEVELS.index(level):
        level = packet.data_level
    ctx.data_level = level
    if held := req.data.get("held_answer"):
        # A stop came after the assistant's answer was accepted and before its change was marked done: the same
        # answer is applied now, and nothing is run or charged again.
        kept = _Outcome(
            changeset=ChangesetIn.model_validate(held["changeset"]),
            problems=[Problem(**p) for p in held.get("problems") or []],
            run_id=held.get("run"),
            searched=bool(held.get("searched")),
            fallback=held.get("fallback"),
        )
        ctx.reads = _reads_of(held, kept.changeset, packet_reads)
        return _apply_outcome(store, cfg, request_id, req, store.plugins.task_kind(req.data["task"]), ctx, kept, now)
    tier = route(
        cfg,
        packet.task.kind,
        input_chars=packet.input_chars,
        quoted_messages=quoted_messages(packet.cleaned.text),
        data_level=level,
        default=task_settings(cfg, store.plugins.task_kind(req.data["task"])).tier,
    )
    tier = pack_tiers.effective(cfg, store.plugins, tier)
    use = req.data.get("use")
    content = content_levels(store, req.data)
    independent = independence(store, cfg, req.data)
    # The person's pick of account is theirs: no escalation away from it.
    stronger = escalation_tier(cfg, tier) if use is None and not req.data.get("returned_from") else None
    # The pictures and voice notes that came with it are read first, as steps of this request: one estimate, one go.
    waits = submission.steps(ws, store, cfg, router, req.data, level, content)
    whole = waits.with_room(packet.task) if waits is not None else packet.task
    estimate, high = request_range(
        cfg, router, whole, tier, stronger, data_level=level, use=use, content=content, independent=independent
    )
    largest, unpriced_whole = estimate, estimate is None
    if waits is not None:
        largest = max(estimate or 0.0, waits.largest)
        estimate, high = waits.with_cost(estimate), waits.with_cost(high)
    account = router.account_for(
        packet.task, tier=tier, data_level=level, use=use, content=content, independent=independent
    )
    _set(
        store,
        request_id,
        range_usd=[round(estimate, 4), round(high or estimate, 4)] if estimate is not None else None,
        range_account=account.provider if account is not None else None,
    )
    named = _named_account(cfg, tier, account, use)
    budgets = cfg.ai.budgets
    if largest is not None and largest > budgets.per_run_usd:
        return needs_you(
            store,
            request_id,
            f"This would cost about {usd(largest)}, above the per-run limit of {usd(budgets.per_run_usd)}. "
            "Hand in less, or raise “Most one run may cost” in Settings, AI spending.",
        )
    over = budget_problem(store, req.data, estimate)
    if over:
        return needs_you(store, request_id, over)
    unpriced = (waits is not None and waits.needs_go) or (
        unpriced_whole
        and pricing.go_needed(
            cfg,
            router.price_state(
                packet.task, tier=tier, data_level=level, use=use, content=content, independent=independent
            ),
        )
    )
    if unpriced and req.data.get("approval") != "granted":
        _set(store, request_id, state="needs_you", approval="required", waiting=UNPRICED_GO)
        return None
    from engine import setup

    if (
        setup.first_go_holds(ws, cfg)
        and req.data.get("approval") != "granted"
        and has_account(cfg, packet.task.kind, level, tier, use, content, independent)
    ):
        # The assistant wasn't turned on yet: its work waits for one go that covers all of it. A request
        # no account can take isn't held for a go it couldn't use; the run says what is missing.
        held: dict[str, object] = {"state": "needs_you", "approval": "required", "waiting": FIRST_GO}
        if estimate is not None:
            held["estimate_usd"] = round(estimate, 4)
        _set(store, request_id, **held)
        return None
    if estimate is not None and estimate > budgets.confirm_above_usd and req.data.get("approval") != "granted":
        # Spending above the configured amount is the person's choice: wait for their go with the estimate shown.
        _set(
            store,
            request_id,
            state="needs_you",
            approval="required",
            estimate_usd=round(estimate, 4),
            waiting=f"{about(estimate, high, named)} Waiting for you to start it.",
        )
        return None
    if req.data.get("sort_pending") and cfg.watch.sorting == "ai":
        # Mail the sorting couldn't be run for waits for it, and never gets its full run first: the holds above (an
        # account, a budget, a go) have said what they have to, and the worker sorts it before it tries this again.
        # With no account for the sorting or for this kind of work, both wait for one, and say so.
        from engine import mail_sorting

        if use is None and all(unserved(cfg, store.plugins, k) for k in (mail_sorting.KIND, req.data["task"])):
            hold_unserved(store, cfg, request_id, str(no_account_for(tier)), {"kind": "no_account"}, attempts_before)
            return None
        _set(
            store,
            request_id,
            state="queued",
            waiting=req.data.get("waiting"),
            cause=req.data.get("cause"),
            attempts=attempts_before,
        )
        return None
    kind = store.plugins.task_kind(req.data["task"])
    draft = None
    if kind.output == "draft" and packet.about is not None:
        draft = {
            "kind": packet.about[0],
            "id": packet.about[1],
            "field": kind.field,
            "base": packet.draft_base,
            "anchors": packet.anchor_units if kind.anchored else None,
            "questions": kind.questions,
            "part": req.data.get("part"),
        }
        if draft["part"]:
            from engine.texts import current, long_text_fields, read_text, units_of

            latest = current(store.read(), packet.about[0], packet.about[1], kind.field)
            base_text = read_text(store, latest.data["sha256"]) if latest else ""
            fmt = long_text_fields(store.plugins.records[packet.about[0]])[kind.field]
            draft["base_text"] = base_text
            draft["units"] = packet.anchor_units or (units_of(store, fmt, base_text) if base_text.strip() else [])
            draft["split"] = lambda text, fmt=fmt: units_of(store, fmt, text)
    waited = offline_since is not None  # already waiting for the network: a repeat miss adds no run record
    # What a follow-up call after a search may cost: the per-run limit, and the amount that needs the person's go unless
    # they gave it.
    # Every account a run may reach (a backup, a fix round, an escalation) is held to this: the per-run limit, and
    # the amount that needs the person's go, or the estimate they said yes to. An unpriced account runs only when
    # unpriced runs need no go, or the go they gave was for an unpriced run.
    # The whole request is held to one amount too: without a go, the amount that needs one; with a go, what was spent
    # before it plus the high figure the person said yes to, fixed at the first dispatch after the go so a retry
    # doesn't widen it. A request that reaches it stops for another go.
    granted = req.data.get("approval") == "granted"
    spend_limit = budgets.per_run_usd
    cap = budgets.confirm_above_usd
    if granted:
        cap = req.data.get("spend_cap_usd")
        if cap is None:
            cap = request_spent(store, request_id) + max(budgets.confirm_above_usd, high or estimate or 0.0)
            _set(store, request_id, spend_cap_usd=round(cap, 4))
        if estimate is not None:
            spend_limit = min(spend_limit, max(budgets.confirm_above_usd, estimate))
    else:
        spend_limit = min(spend_limit, budgets.confirm_above_usd)
    budget = _Budget(request_id, spend_limit, cap, granted)
    unpriced_ok = granted and unpriced_whole  # the go was for a run with no price
    trail = _Trail(cfg.dispatch.keep_stopped_answer_chars)
    stopped = None
    if waits is not None and has_account(cfg, packet.task.kind, level, tier, use, content, independent):
        stopped = submission.read_parts(
            ws,
            store,
            cfg,
            router,
            request_id,
            waits,
            level=level,
            content=content,
            budget=budget,
            offline_known=waited,
            timing=step,
        )
        if stopped is None:
            # Every part is text now: the whole is read, from a packet that holds it all.
            _set(store, request_id, attempts=attempts_before)
            return _process(ws, store, cfg, router, request_id, step, now=now, started=None, pool=pool)
    first = stopped or _rounds(
        store,
        cfg,
        router,
        packet.task,
        tier,
        request_id,
        ctx,
        previous_ops,
        level,
        use,
        content,
        draft,
        independent,
        offline_known=waited,
        ws=ws,
        budget=budget,
        unpriced_ok=unpriced_ok,
        trail=trail,
        step=step,
    )
    if first.abandoned:
        return None
    outcome = first
    second_estimate = (
        router.estimate(packet.task, tier=stronger, data_level=level, content=content, independent=independent)
        if first.escalate and stronger
        else None
    )
    if second_estimate is not None:
        within = second_estimate <= budget.limit(store)
    else:
        second_state = (
            router.price_state(packet.task, tier=stronger, data_level=level, content=content, independent=independent)
            if first.escalate and stronger
            else None
        )
        within = second_state is None or pricing.allowed_without_price(cfg, second_state, unpriced_ok)
    if first.escalate and stronger and stronger != tier and within and not _closed(store, request_id):
        # One re-run on the stronger tier when checks still fail; it counts toward budgets like any run.
        second = _rounds(
            store,
            cfg,
            router,
            packet.task,
            stronger,
            request_id,
            ctx,
            previous_ops,
            level,
            None,
            content,
            draft,
            independent,
            offline_known=waited,
            ws=ws,
            budget=budget,
            unpriced_ok=unpriced_ok,
            trail=trail,
            step=step,
        )
        if second.abandoned:
            return None
        if second.changeset is not None or first.changeset is None:
            outcome = second if second.stop is None or first.changeset is None else first
        if second.cause and second.cause.get("kind") in ("offline", "no_work"):
            outcome = second  # a re-run that found no network or did no work is a wait, never the first answer's end
    if _closed(store, request_id):
        return None  # the request was closed or replaced while the assistant worked: nothing of this run is written
    if outcome.cause and outcome.cause.get("kind") == "offline":
        # The network is down: the request stays in line, no try is counted, and it is looked at again after a short
        # wait. Since when is kept from the first time it found no network.
        return wait_for_network(store, cfg, request_id, now, since=offline_since, attempts=attempts_before)
    if outcome.cause and outcome.cause.get("kind") == "no_work":
        # The run did nothing (a program that only printed a banner, or a call the computer's sleep cut off): no
        # attempt and no automatic retry is used, and it is tried again after a wait, a few times before the person.
        return wait_after_no_work(
            store,
            cfg,
            request_id,
            now,
            before,
            attempts=attempts_before,
            not_noted=bool(outcome.cause.get("not_noted")),
        )
    if outcome.cause and outcome.cause.get("kind") == "identity":
        # An agent's sign-in changed (or isn't set for the material's level): the work waits in line, untouched, until
        # the person answers; Keep, a check that finds the sign-in back, or a change of the settings lets it go.
        _set(store, request_id, state="queued", waiting=outcome.stop, cause=outcome.cause)
        return None
    if outcome.cause and outcome.cause.get("kind") == "no_account":
        # No AI account serves this kind of work yet: the request waits in line, untouched and with no try counted, and
        # goes when an account is added (Today's line says to add one). It is no failure, so there is nothing to retry.
        # Its words name the kind of work that has no account; the others of that kind waiting in line take them too.
        hold_unserved(store, cfg, request_id, outcome.stop or NO_ACCOUNT_WAITING, outcome.cause, attempts_before)
        return None
    if outcome.cause and outcome.cause.get("kind") == "budget":
        # A spending limit holds it: it stays in line with why and until when, and goes when the period rolls over
        # or the limit is raised.
        _set(store, request_id, state="queued", waiting=outcome.stop, cause=outcome.cause, attempts=attempts_before)
        return None
    if outcome.cause and outcome.cause.get("kind") == "paused":
        # Every account that could take it is waiting for a limit to reset: it stays in line and runs by itself then.
        _set(store, request_id, state="queued", waiting=outcome.stop, cause=outcome.cause)
        return None
    if outcome.changeset is None or (outcome.stop is not None and outcome.retry):
        # A later round that ended in a failure another try may clear is a retry too, even though an earlier round's
        # answer exists: nothing that is fixing itself is shown as a stop.
        _keep_stopped(store, request_id, trail, req.data.get("retries", 0) + 1)
        return stop_or_retry(store, cfg, request_id, outcome, now)
    if outcome.stop is not None:
        _keep_stopped(store, request_id, trail, req.data.get("retries", 0) + 1)
        if _leaves_as_is(store, request_id, outcome):
            return facts_tidy.close(store, request_id, facts_tidy.LEFT)
        return needs_you(store, request_id, outcome.stop, cause=outcome.cause)
    rounds = _rounds_with(req.data.get("stopped_rounds") or [], trail, req.data.get("retries", 0) + 1)
    return _apply_outcome(store, cfg, request_id, req, kind, ctx, outcome, now, rounds=rounds)


class _ClosedMeanwhile(StoreError):
    """The request was removed or replaced while its answer was being applied: nothing of the answer is kept."""


def _still_own(store: Store, source_id: str) -> bool:
    source = store.read().get("source", source_id)
    return source is not None and source.data["trust"] == "trusted"


def _apply_outcome(
    store: Store,
    cfg: Config,
    request_id: str,
    req: Any,
    kind: Any,
    ctx: Context,
    outcome: _Outcome,
    now: datetime,
    *,
    rounds: list[dict[str, Any]] | None = None,
) -> str | None:
    """Apply an accepted answer and mark its request done in the same transaction. The answer is first kept on the
    request, so a stop between accepting and applying it applies the same answer on the next start (no second run, no
    second charge); a change that fails clears it, so the retry asks the assistant again."""
    changeset, problems, run_id = outcome.changeset, outcome.problems, outcome.run_id
    assert changeset is not None
    ctx.searched = outcome.searched
    if ctx.inputs.source and not _still_own(store, ctx.inputs.source):
        ctx.inputs.trust = "untrusted"  # the person took back that they wrote it while it was being read
    trust = ctx.inputs.trust  # material a search brought in from outside content makes the work untrusted
    changeset = side_needed.with_side_asked(changeset, ctx)
    own_note = req.data["task"] == "notes" and trust == "trusted" and not req.data.get("source")
    if own_note and changeset.ask and not changeset.ops:
        # The person's own note is a question to the assistant: the same request becomes an ask, answered from the
        # guide and the records (6.25). Pasted or outside material never does this.
        _set(store, request_id, task="ask", state="queued", waiting="With the assistant, starting now")
        return None
    kept_answer = {
        "changeset": changeset.model_dump(mode="json"),
        "problems": [asdict(p) for p in problems],
        "run": run_id,
        "searched": outcome.searched,
        "fallback": outcome.fallback,
        # What the assistant had read when it answered, so an edit made while the app was closed is still seen.
        "reads": [[kind, record_id, version] for (kind, record_id), version in ctx.reads.items()],
    }
    if not _set(store, request_id, held_answer=kept_answer):
        return None
    changeset = changeset.model_copy(update={"ops": localize_ops(changeset.ops, cfg)})
    if kind.name == follow_on.TASK:
        changeset, problems = follow_on.without_lone_notes(changeset, problems)
    if kind.name == guess_fit.TASK:
        changeset = guess_fit.with_marks(changeset, req.data)  # every hand-over is a marked guess
    if kind.name == facts_tidy.TASK:
        changeset = facts_tidy.with_own_words(changeset, cfg, store.read(), req.data)
    if kind.name == "notes" and ctx.actor != "pm":
        # A delivery's number that still stands nowhere in the input is left out, never kept as the assistant wrote it.
        changeset = order_numbers.with_written_numbers(changeset, ctx.inputs.texts(), store.read())
        problems = [p for p in problems if p.check != "number-as-written"]
    if kind.name == "notes":
        # A booking the input carries as structured data becomes the app's own calendar entry, by rules.
        read = changeset.ops
        changeset = booking_entries.add_to(changeset, cfg, store.read(), ctx.inputs.raw_input)
        # A calendar event the input is the text of stands on the schedule already: a copy of it is never made.
        changeset = entry_same.without_copies(changeset, cfg, store.read(), ctx.inputs.source)
        problems = moved_with(problems, read, changeset.ops)
        if not changeset.ops and (words := own_note_text(store.read(), ctx)):
            # The person's own note is never dropped: an answer that still keeps nothing keeps the note itself.
            kept = CHANGESET.validate_python(
                {"ops": [{"op": "note", "text": words}]}, context={"op_models": store.plugins.ops}
            ).ops
            changeset = changeset.model_copy(update={"ops": kept})
    extra = quality.claims(store, run_id, changeset.applied, changeset.missing, changeset.omitted)
    if outcome.fallback is not None and quality.first_run_on(store, run_id) == outcome.fallback:
        extra["first_on_account"] = outcome.fallback

    def mark_done(tx: Any, cs_id: str) -> None:
        cur = tx.get("request", request_id)
        if _is_closed(cur):
            raise _ClosedMeanwhile  # takes the whole change back with this transaction
        tx.update(
            "request",
            request_id,
            {
                "state": "review",
                "waiting": None,
                "changeset": cs_id,
                "held_answer": None,
                "stopped_answer": None,
                # The rounds stay, so a request that ended well still says why it took several (behind Details).
                "stopped_rounds": rounds if rounds is not None else cur.data.get("stopped_rounds") or [],
            },
            _ENGINE,
            read_version=cur.version,
        )
        # The kept answers leave no copy in the history: this one, and that of an earlier try that stopped.
        tx.redact_ledger("request", request_id, ["held_answer", "stopped_answer"])
        # A run on the person's answer that settled nothing reopens its question in this same transaction, so a stop
        # after the change is kept can't leave the question answered.
        answer_effect.reopen_with(tx, request_id, cs_id)

    try:
        cs_id = apply_changeset(
            changeset,
            problems,
            ctx,
            run=run_id,
            now=now,
            extra=extra,
            all_or_nothing=getattr(kind, "all_or_nothing", False),
            labeler=store.plugins.answer_labels(kind),
            finish=mark_done,
        )
    except _ClosedMeanwhile:
        _drop_held_answer(store, request_id)
        return None
    except ChangeFailed as failed:
        # Nothing of the change was kept: the work goes back to the assistant to be done again, as a failed run does.
        log.warning("Request %s: the change couldn't be kept", request_id)
        content_log.keep(f"Request {request_id}: the change couldn't be kept", str(failed))
        _drop_held_answer(store, request_id)
        return stop_or_retry(store, cfg, request_id, _Outcome(retry=str(failed), stop=str(failed)), now)
    except Exception:
        _drop_held_answer(store, request_id)  # an error is not a stop: the retry asks the assistant afresh
        raise
    if ctx.inputs.trust != "trusted":
        document_author.let_through_late(store, cfg, ctx.inputs.source, ctx.inputs.raw_input, now)
    if run_id is not None:
        record_applied(store, run_id, cs_id)
    if answer_effect.after_run(store, store.read().get("request", request_id), cs_id, now):
        return cs_id  # the person's answer changed nothing: sent back once, then Today asks them to look
    if _nothing_to_do(req.data, kind.name, changeset, problems) or (kind.name == "ask" and _answer_only(store, cs_id)):
        close_nothing_to_do(store, cs_id)
    if learn.is_learning(kind.name):
        learn.finish(store, request_id, cs_id)
    if kind.name == follow_on.TASK:
        follow_on.finish(store, request_id, cs_id)
    if kind.name == guess_fit.TASK:
        guess_fit.finish(store, request_id, cs_id)
    if kind.name == facts_tidy.TASK:
        facts_tidy.finish(store, request_id, cs_id)
    if kind.name == person_look.TASK:
        person_look.finish(store, request_id, cs_id)
    if kind.name == delivery_arrival.TASK:
        delivery_arrival.finish(store, request_id, cs_id)
    if kind.name == week_ahead.TASK:
        week_ahead.finish(store, request_id, cs_id)
    if kind.name == week_goals.TASK:
        week_goals.finish(store, request_id, cs_id)
    if kind.name == area_offers.TASK:
        area_offers.finish(store, request_id, cs_id)
        offer_mail.settle(store, cfg, now)
    if _applied_something(store, cs_id):
        retire_earlier_attempts(store, request_id)
    return cs_id


def _reads_of(
    held: dict[str, Any], changeset: ChangesetIn, now_read: dict[tuple[str, str], int]
) -> dict[tuple[str, str], int]:
    """The versions the assistant had read when it gave an answer that was kept through a stop, never those of the
    packet built again since: an edit in between would be compared with itself. An answer kept by a version that
    didn't note them counts every record it would write over as changed since, so the person looks first."""
    if "reads" in held:
        return {(kind, record_id): version for kind, record_id, version in held["reads"]}
    return {**now_read, **{key: 0 for op in changeset.ops for key in overwritten_by(op)}}


def _drop_held_answer(store: Store, request_id: str) -> None:
    """Forget the answer kept on a request, in the record and in its history."""
    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        tx.update("request", request_id, {"held_answer": None}, _ENGINE, read_version=cur.version)
        tx.redact_ledger("request", request_id, ["held_answer"])


def person_is_set(store: Store, cfg: Config) -> bool:
    """Whether the workspace has a person it is for: one set in the settings whose record exists."""
    person = cfg.workspace.user.person
    return bool(person) and store.read().get("person", person) is not None


def has_account(
    cfg: Config,
    kind: str,
    level: str,
    tier: str,
    use: str | None,
    content: frozenset[str],
    independent: Independence | None,
) -> bool:
    """Whether some account is set up to take this work."""
    try:
        choices(cfg, kind, level, tier=tier, use=use, content=content, independent=independent)
    except NoProvider:
        return False
    return True


def _data_level(store: Store, request: dict) -> str:
    """How sensitive the material in a request is: work on a record (named, or whose stage entry started it) carries
    that record, at its record type's level, or the level kept on it when it is a file or a source; the person's choice
    on the request and the level kept on its source only raise it."""
    about = target_of(store, request)
    model = store.plugins.records.get(about[0]) if about else None
    level = model.data_level if model is not None else "internal"
    for said in (
        _target_level(store, about),
        request.get("sensitivity"),
        _source_level(store, request),
        provenance.level_of(request),
    ):
        if said in LEVELS and LEVELS.index(said) > LEVELS.index(level):
            level = said
    return level


def _with_record_level(store: Store, request: dict, kept: dict) -> dict:
    """The provenance a packet kept, raised to the level of the record the work is about when that is higher, so a run
    held at the data-level gate on a restricted record never shows the level of what the packet happened to carry."""
    if target_of(store, request) is None:
        return kept
    level = _data_level(store, {**request, "provenance": None})
    if kept.get("level") in LEVELS and LEVELS.index(level) > LEVELS.index(kept["level"]):
        return {**kept, "level": level}
    return kept


def _target_level(store: Store, about: tuple[str, str] | None) -> str | None:
    """The data level kept on the file or source a request is about, if that is what it is about."""
    if about is None or about[0] not in ("file", "source"):
        return None
    target = store.read().get(*about)
    return target.data.get("sensitivity") if target is not None else None


def _source_level(store: Store, request: dict) -> str | None:
    """The data level kept on the source a request is about, if it has one."""
    source = store.read().get("source", request["source"]) if request.get("source") else None
    return source.data.get("sensitivity") if source is not None else None


def ops_for_level(store: Store, ops: tuple[str, ...], level: str) -> tuple[str, ...]:
    """The ops a run at this data level may use: an op that writes a record type more sensitive than the run's
    material isn't offered, so a note handed in as internal never feeds restricted records."""
    allowed = []
    for name in ops:
        writes = getattr(store.plugins.ops.get(name), "writes", {}) or {}
        levels = [getattr(store.plugins.records.get(kind), "data_level", "internal") for kind in writes]
        if all(lv not in LEVELS or LEVELS.index(lv) <= LEVELS.index(level) for lv in levels):
            allowed.append(name)
    return tuple(allowed)


def _priced_as_process_does(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    now: datetime | None,
    use: str | None,
    ask: Callable[..., Any],
) -> Any:
    """What `ask` (the router's `estimate` or `price_state`) says of a queued request, as `process` would put it: from
    its packet, on the account its tier would use. None when the packet can't be built or the request is gone."""
    now = now or datetime.now(UTC)
    req = store.read().get("request", request_id)
    if req is None:
        return None
    try:
        packet = build(ws, store, cfg, request_id, now.astimezone(zone(cfg)).date())
    except PacketRefused:
        return None
    level = _data_level(store, req.data)
    if packet.data_level and LEVELS.index(packet.data_level) > LEVELS.index(level):
        level = packet.data_level
    tier = route(
        cfg,
        packet.task.kind,
        input_chars=packet.input_chars,
        quoted_messages=quoted_messages(packet.cleaned.text),
        data_level=level,
        default=task_settings(cfg, store.plugins.task_kind(req.data["task"])).tier,
    )
    tier = pack_tiers.effective(cfg, store.plugins, tier)
    return ask(
        packet.task,
        tier=tier,
        data_level=level,
        use=use or req.data.get("use"),
        content=content_levels(store, req.data),
        independent=independence(store, cfg, req.data),
    )


def estimate_request(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    now: datetime | None = None,
    use: str | None = None,
) -> float | None:
    """What a queued request would cost to run, priced as `process` prices it: from its packet, on the account its tier
    would use. None when the packet can't be built, no account takes the work, or the price isn't known."""
    return _priced_as_process_does(ws, store, cfg, router, request_id, now, use, router.estimate)


def run_price_request(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    now: datetime | None = None,
    use: str | None = None,
) -> Any:
    """What one run of a queued request's packet costs, at the full price and with the packet's stable part served from
    the account's cache (`Router.run_price`); None when the packet can't be built or the price isn't known."""
    return _priced_as_process_does(ws, store, cfg, router, request_id, now, use, router.run_price)


def run_price_ordinary(ws: Workspace, store: Store, cfg: Config, router: Router, level: str) -> Any:
    """What reading one message costs before any was read: a message of `watch.estimate_message_chars` on the account
    such work would use (`Router.run_price`); None when the price isn't known."""
    from engine.packet import ordinary_task

    chars = cfg.watch.estimate_message_chars
    task = ordinary_task(ws, store, cfg, chars)
    tier = route(
        cfg,
        task.kind,
        input_chars=chars,
        quoted_messages=0,
        data_level=level,
        default=task_settings(cfg, store.plugins.task_kind(task.kind)).tier,
    )
    return router.run_price(task, tier=pack_tiers.effective(cfg, store.plugins, tier), data_level=level)


def price_state_request(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    now: datetime | None = None,
    use: str | None = None,
) -> str | None:
    """Whether a queued request's cost is `priced`, `flat` or `unknown` on the account it would use (design 6.16); None
    when the packet can't be built or no account takes it."""
    return _priced_as_process_does(ws, store, cfg, router, request_id, now, use, router.price_state)


def content_levels(store: Store, request: dict) -> frozenset[str]:
    """The content levels a request's material carries: those the person set on the record it is about, and on that
    record's project (or the record itself when it is a project) and every project above it."""
    about = target_of(store, request)
    record = store.read().get(*about) if about else None
    if record is None:
        return frozenset()
    found: set[str] = set()
    model = store.plugins.records.get(record.kind)
    if model is not None and model.content_levels_field:
        found |= set(record.data.get(model.content_levels_field) or [])
    project_id = record.data.get("project") if record.kind != "project" else None
    from engine import areas

    inside = record.id if record.kind == "project" else project_id
    if isinstance(inside, str):
        found |= set(areas.levels_of(store.read(), inside))
    return frozenset(found)


def independence(store: Store, cfg: Config, request: dict) -> Independence | None:
    """For a check, what it must be independent of: the accounts of the AI runs that wrote the record it is about (its
    accepted, merged and pending text versions, and changes AI runs applied to it, other checks aside), and whether the
    person accepts one of them. None for other work."""
    kind = store.plugins.task_kind(request["task"])
    if kind.role != "check":
        return None
    configured = cfg.ai.tasks.get(kind.name)
    same = configured.same_account if configured is not None and configured.same_account is not None else None
    if same is None:
        same = cfg.ai.roles.check.same_account
    about = target_of(store, request)
    if about is None:
        return Independence(frozenset(), same)
    view = store.read()
    runs: set[str] = set()
    for version in view.find("text_version", {"owner_kind": about[0], "owner_id": about[1]}):
        if version.data.get("run") and version.data["status"] != "discarded":
            runs.add(version.data["run"])
    target = {"kind": about[0], "id": about[1]}
    for changeset in view.list("changeset"):
        if changeset.data.get("run") and any(
            o["status"] == "applied" and target in o.get("records", []) for o in changeset.data["ops"]
        ):
            runs.add(changeset.data["run"])
    accounts = set()
    for run in (view.get("run", r) for r in runs):
        writer = store.plugins.tasks.get(run.data["task"]) if run is not None else None
        if run is not None and (writer is None or writer.role != "check"):
            accounts.add(run.data["provider"])
    return Independence(frozenset(accounts), same)


@dataclass
class _Outcome:
    changeset: ChangesetIn | None = None
    problems: list = field(default_factory=list)
    run_id: str | None = None
    stop: str | None = None  # why the PM is needed instead of a changeset
    cause: dict | None = None  # what the screen can offer to clear the stop, when it has a way to
    escalate: bool = False  # the answer still fails its checks: a stronger tier may do better
    abandoned: bool = False  # the request was closed or replaced before a follow-up call: nothing more is asked
    retry: str | None = None  # a run that gave no usable answer or failed: why, in a few words; it is tried again
    searched: bool = False  # the run asked to search the workspace before it answered
    fallback: str | None = None  # the account that answered, when it stands in a tier's fallback chain


UNREADABLE_CUT = "The answer was cut off at the output limit."
SAME_ANSWER = "The answer was the same as the one before it."


class _Trail:
    """What a request's rounds turned down and the last answer as given, kept so a request that stops can show why.
    One trail runs through every tier a dispatch tries, so the rounds are numbered across them."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.rounds: list[dict[str, Any]] = []
        self.answer: str | None = None

    def keep(self, text: str) -> None:
        self.answer = text[: self.limit] if text else None

    def turned_down(self, reasons: list[str], checks: list[str]) -> None:
        """A round sent back or refused: its reasons in words, for the person, and the names of the checks that found
        them, which are all a report carries (the words can quote the answer)."""
        self.rounds.append(
            {
                "round": len(self.rounds) + 1,
                "reasons": [r for r in reasons if r.strip()],
                "checks": list(dict.fromkeys(checks)),
            }
        )


def _reasons(problems: list) -> list[str]:
    """The reasons an answer was sent back or refused, in plain words: no op numbers, no quoted passages."""
    return [
        f"{p.message.strip()} {p.guidance.strip()}".strip() if p.guidance else p.message.strip()
        for p in problems
        if p.severity in ("refuse", "return")
    ]


#: The marks of a tool call or a tool's result a model typed out as text instead of answering: an agent with its tools
#: off sometimes writes one, invents its result, and repeats both until its output limit ends the run.
_TYPED_TOOL_MARKS = ("<invoke name=", "<tool_result>", "<function_calls>", "<parameter name=", "</tool_use>")
TYPED_TOOLS_WHY = "The answer typed out tool calls and their results instead of answering."
TYPED_TOOLS = (
    "Your previous answer typed out tool calls and made-up tool results instead of the answer. You have no tools here, "
    "and nothing you type is run. Answer again with the JSON object only."
)


def _typed_tool_calls(text: str) -> bool:
    """Whether an answer that couldn't be read holds tool calls or tool results the model typed out as text."""
    return any(mark in (text or "") for mark in _TYPED_TOOL_MARKS)


def _checks(problems: list) -> list[str]:
    """The names of the checks that sent an answer back or refused it: what a report may carry of a round."""
    return [p.check for p in problems if p.severity in ("refuse", "return")]


def _keep_stopped(store: Store, request_id: str, trail: _Trail, tries: int) -> None:
    """Keep on the request the last answer and each round's reasons, for the try that just ended. Earlier tries'
    rounds stay, labeled by try; nothing here leaves the computer unless the person sends a report. The answer can
    quote the mail it was about, so it is kept on the request alone: the history never holds it, so there is nothing
    left there once the request is finished or let go."""
    if not trail.rounds and trail.answer is None:
        return
    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        if cur is None:
            return
        kept = _rounds_with(cur.data.get("stopped_rounds") or [], trail, tries)
        changes = {"stopped_answer": trail.answer, "stopped_rounds": kept}
        tx.update("request", request_id, changes, _ENGINE, read_version=cur.version)
        tx.redact_ledger("request", request_id, ["stopped_answer"])


def _rounds_with(earlier: list[dict[str, Any]], trail: _Trail, tries: int) -> list[dict[str, Any]]:
    """The request's rounds with the try that just ended in place of any it had for that try, the newest kept."""
    kept = [r for r in earlier if r.get("attempt") != tries]
    kept += [{"attempt": tries, **r} for r in trail.rounds]
    return kept[-STOPPED_ROUNDS_KEPT:]


STOPPED_ROUNDS_KEPT = 30

#: Run errors from no network or a run that did no work: what they cost is not the request's.
OUTAGE_KINDS = frozenset({"offline", "no_work"})


def _counts(run: Any) -> bool:
    return not run.data.get("no_work") and run.data.get("error_kind") not in OUTAGE_KINDS


def request_spent(store: Store, request_id: str) -> float:
    """What the AI work on a request has cost so far, leaving out runs an outage cut off."""
    return sum(
        run.data.get("cost_usd") or 0.0 for run in store.read().find("run", {"request": request_id}) if _counts(run)
    )


def spent_on(runs: Any) -> float | None:
    """What a request's AI work has cost, as `request_spent` counts it, from the runs of that request, or None when
    none of them was priced. The caller finds the runs through the index on a run's request (`Tx.runs_of`)."""
    priced = [run.data["cost_usd"] for run in runs if run.data.get("cost_usd") is not None and _counts(run)]
    return sum(priced) if priced else None


def maybe_charged_on(runs: Any) -> float | None:
    """Of what a request's AI work has cost (`spent_on`), the estimates of calls that got no answer and may have been
    charged; None when there is none."""
    found = [
        run.data["cost_usd"]
        for run in runs
        if run.data.get("cost_basis") == "maybe_charged" and run.data.get("cost_usd") and _counts(run)
    ]
    return sum(found) if found else None


def request_range(
    cfg: Config, router: Router, task: AiTask, tier: str, stronger: str | None, **where: Any
) -> tuple[float | None, float | None]:
    """What a whole request may cost, low and high: low is one call on its tier; high adds every fix round and search
    round on that tier and, when a stronger tier may take over, the same on that tier. (None, None) when the first
    call can't be priced; a stronger tier that can't be priced adds nothing to high."""
    low = router.estimate(task, tier=tier, **where)
    if low is None:
        return None, None
    calls = 1 + cfg.dispatch.fix_rounds + cfg.dispatch.knowledge.search_rounds
    high = low * calls
    if stronger and stronger != tier and where.get("use") is None:
        second = router.estimate(task, tier=stronger, **{k: v for k, v in where.items() if k != "use"})
        high += (second or 0.0) * calls
    return low, high


@dataclass
class _Budget:
    """What a request may still spend: each call at most `per_call`, and all of its calls together at most `cap`
    (the amount that needs the person's go, or what their go covered). Outage runs don't count."""

    request_id: str
    per_call: float
    cap: float
    granted: bool

    def limit(self, store: Store) -> float:
        return max(0.0, min(self.per_call, self.cap - request_spent(store, self.request_id)))

    def reached(self, store: Store) -> bool:
        """Whether what is left of the whole request's amount, not the per-call limit, is what stops the next call."""
        return self.cap - request_spent(store, self.request_id) < self.per_call

    def stop(self, store: Store) -> str:
        spent = request_spent(store, self.request_id)
        allowed = "your go covered" if self.granted else "it may spend without your go"
        return f"Spent {usd(spent)} of the {usd(self.cap)} {allowed}. Give another go to finish it."


def search_request(text: str) -> workspace_search.Query | None:
    """What an answer asks to search for, when it is a search request instead of ops: an object with a `search` and no
    ops. None for any other answer."""
    try:
        data = _json_object(text)
    except Unreadable:
        return None
    if not isinstance(data, dict) or "search" not in data or data.get("ops"):
        return None
    return workspace_search.query_from(data["search"])


def _call(
    store: Store,
    router: Router,
    task: AiTask,
    out: _Outcome,
    request_id: str,
    tier: str | None,
    data_level: str,
    use: str | None,
    content: frozenset[str],
    independent: Independence | None,
    offline_known: bool,
    budget: _Budget | None = None,
    unpriced_ok: bool = True,
    step: _Step | None = None,
) -> object | None:
    """One call, recording its run id on `out`. Returns the result, or None when the call ended the work: `out` then
    holds why. A request the person removed, or another took the place of, is never sent (`sending`)."""
    with sending(store, request_id) as ours:
        if not ours:
            out.abandoned = True
            return None
        return _made(
            store,
            router,
            task,
            out,
            request_id,
            tier,
            data_level,
            use,
            content,
            independent,
            offline_known,
            budget,
            unpriced_ok,
            step,
        )


def _made(
    store: Store,
    router: Router,
    task: AiTask,
    out: _Outcome,
    request_id: str,
    tier: str | None,
    data_level: str,
    use: str | None,
    content: frozenset[str],
    independent: Independence | None,
    offline_known: bool,
    budget: _Budget | None = None,
    unpriced_ok: bool = True,
    step: _Step | None = None,
) -> object | None:
    """The call `_call` allowed. A call the request's remaining amount can't cover stops it for another go."""
    spend_limit = budget.limit(store) if budget is not None else None
    asked = time.monotonic()
    try:
        result, choice, out.run_id = router.call(
            task,
            request_id=request_id,
            tier=tier,
            data_level=data_level,
            use=use,
            content=content,
            independent=independent,
            offline_known=offline_known,
            spend_limit=spend_limit,
            unpriced_ok=unpriced_ok,
        )
    except AccountPaused as err:
        out.stop, out.cause = str(err), err.cause
    except NetworkOffline:
        # No account could be reached at all: the work waits for the network, which is no failure and no try.
        out.stop, out.cause = OFFLINE_WAITING, {"kind": "offline"}
    except spending.NotNoted:
        # The call couldn't be noted durably, so it never started: a wait like a run that did no work, no try counted.
        out.stop, out.cause = NOT_NOTED, {"kind": "no_work", "not_noted": True}
    except (BudgetReached, NoProvider) as err:
        if isinstance(err, BudgetReached) and budget is not None and budget.reached(store):
            out.stop, out.cause = budget.stop(store), {"kind": "spend_cap"}
        elif isinstance(err, BudgetReached) and err.period:
            # A daily or monthly limit is a wait for its period to roll over or for the limit to be raised: no
            # failure and no try is counted.
            out.stop = str(err)
            out.cause = {"kind": "budget", "period": err.period, "until": _period_end(router, err.period).isoformat()}
        else:
            out.stop = str(err)
            out.cause = _identity_cause(err) or _data_level_cause(err) or _no_account_cause(err)
    except AiError as err:
        if err.kind == "no_work":
            # The run did no work: it is no answer to send back, no failure of the model and no try.
            out.stop, out.cause = NO_WORK, {"kind": "no_work"}
        else:
            out.stop = _refused(store, None, err.detail) if err.kind == "refused" else _ai_failure(err)
            if err.kind == "timeout":
                out.stop = too_slow(router.cfg, err)
            out.retry = failure_in_words(err) if err.kind in RETRIED else None
            if step is not None:
                step.reached()
    else:
        if step is not None:
            step.reached()
            step.answered(time.monotonic() - asked)
        tier_account = router.cfg.ai.tiers[choice.tier].use if choice.tier in router.cfg.ai.tiers else ""
        out.fallback = (
            choice.provider if use is None and f"{choice.provider}/{choice.model_key}" != tier_account else None
        )
        return result
    if step is not None:
        step.answered(time.monotonic() - asked)
    return None


def _may_quote(inputs: Inputs, hits: list[workspace_search.Hit]) -> None:
    """Count what a search brought among what an answer to the person may rest on, each line under its own record. The
    words searched for are not part of it. Only for a question the person asked: work on an input quotes that input."""
    lines = "\n".join(workspace_search.line_of(hit) for hit in hits)
    if lines:
        inputs.raw_input = f"{inputs.raw_input}\n\n{lines}"
        inputs.places = (*inputs.places, (cite_places.RECORDS, lines))
        inputs.found = (*inputs.found, *workspace_search.shown_words(hits))


def _record_search(store: Store, run_id: str | None, query: workspace_search.Query, found: int) -> None:
    """Add a search to the knowledge log of the run that asked for it."""
    if run_id is None:
        return
    with store.transaction() as tx:
        run = tx.get("run", run_id)
        if run is None:
            return
        log_ = dict(run.data.get("knowledge") or {})
        searches = [*log_.get("searches", []), {"words": query.words, "kinds": list(query.kinds), "results": found}]
        tx.update("run", run_id, {"knowledge": {**log_, "searches": searches}}, _ENGINE, read_version=run.version)


def _record_refusals(store: Store, run_id: str | None, problems: list) -> None:
    """Add the checks that refused an answer to the knowledge log of the run that gave it, whether or not a fix round
    later repairs it."""
    names = {p.check for p in problems if p.severity == "refuse"}
    if run_id is None or not names:
        return
    with store.transaction() as tx:
        run = tx.get("run", run_id)
        if run is None:
            return
        log_ = dict(run.data.get("knowledge") or {})
        seen = sorted({*log_.get("refused_checks", []), *names})
        tx.update("run", run_id, {"knowledge": {**log_, "refused_checks": seen}}, _ENGINE, read_version=run.version)


def _request_data(store: Store, request_id: str) -> dict:
    found = store.read().get("request", request_id)
    return dict(found.data) if found is not None else {}


def _rounds(
    store: Store,
    cfg: Config,
    router: Router,
    base: AiTask,
    tier: str,
    request_id: str,
    ctx: Context,
    previous_ops: list | None,
    data_level: str = "internal",
    use: str | None = None,
    content: frozenset[str] = frozenset(),
    draft: dict | None = None,
    independent: Independence | None = None,
    offline_known: bool = False,
    ws: Workspace | None = None,
    budget: _Budget | None = None,
    unpriced_ok: bool = True,
    trail: _Trail | None = None,
    step: _Step | None = None,
) -> _Outcome:
    """Ask on one tier, sending a failing answer back up to `dispatch.fix_rounds` times with what was wrong. A refusal
    stops at once: no fix round, no other account, no escalation. An answer that asks to search the workspace is
    answered with the results and asked again, up to `dispatch.knowledge.search_rounds` times; a search is no failure
    and uses up no fix round, but each call is recorded and counted like any other."""
    trail = trail if trail is not None else _Trail(cfg.dispatch.keep_stopped_answer_chars)
    task = base
    shown = base.request  # the request as every round of this task starts from it: with the search results so far
    out = _Outcome()
    searches = 0
    #: The ops of the answer last sent back that had no problem, and what was wrong with the rest: the next answer
    #: must keep each of them (a correction fixes the failing op and never drops one that was fine).
    fine: list[str] | None = None
    wrong = ""
    judgment_asked = False  # a judgment lint went back once: the assistant's answer to it stands (`JUDGMENT_LINTS`)
    first: _Outcome | None = (
        None  # an answer that went back only for what it left unsaid: it stands if nothing better comes
    )
    for attempt in range(cfg.dispatch.fix_rounds + 1):
        last = attempt == cfg.dispatch.fix_rounds
        if attempt and _closed(store, request_id):
            return _Outcome(run_id=out.run_id, abandoned=True)  # a fix round only runs while its cause stands
        result = _call(
            store,
            router,
            task,
            out,
            request_id,
            tier,
            data_level,
            use,
            content,
            independent,
            offline_known,
            budget,
            unpriced_ok,
            step,
        )
        if result is None and first is not None and not out.abandoned:
            return first
        if result is None:
            return _Outcome(
                changeset=out.changeset,
                problems=out.problems,
                run_id=out.run_id,
                stop=out.stop,
                cause=out.cause,
                retry=out.retry,
                abandoned=out.abandoned,
            )
        while draft is None and not result.refused and ws is not None:
            query = search_request(result.text)
            if query is None or searches >= cfg.dispatch.knowledge.search_rounds:
                break
            limits = cfg.dispatch.knowledge
            before = store.version_snapshot()  # the versions before the search, looked up for the records it finds
            try:
                hits = workspace_search.search(
                    ws,
                    store,
                    query,
                    limit=limits.search_results,
                    level=data_level,
                    exclude_sources=[ctx.inputs.source] if ctx.inputs.source else (),
                    sides=provenance.search_sides(store, cfg, _request_data(store, request_id)),
                )
                held = {
                    key: before[key] for hit in hits if (key := (hit.record_kind, hit.id)) in before
                }  # a record the run found is one it read: its overwrite is held like any other
            finally:
                before.close()
            _record_search(store, out.run_id, query, len(hits))
            searches += 1
            # what the round added is part of what the request carries, before the next call is admitted
            folded = provenance.fold_hits(store, cfg, _request_data(store, request_id).get("provenance"), hits)
            _set(store, request_id, provenance=folded)
            if LEVELS.index(folded["level"]) > LEVELS.index(data_level):
                data_level = folded["level"]
            for key, version in held.items():
                ctx.reads.setdefault(key, version)
            if any(hit.untrusted for hit in hits):
                ctx.inputs.trust = "untrusted"  # what comes back from outside content keeps everything after it so
            if _request_data(store, request_id).get("task") == "ask":
                _may_quote(ctx.inputs, hits)
            shown = shown + "\n\n" + workspace_search.render(hits, query, searches, limits.search_rounds - searches)
            task = replace(task, request=shown)
            if budget is not None:
                again = router.estimate(
                    task, tier=tier, data_level=data_level, use=use, content=content, independent=independent
                )
                if again is not None and again > budget.limit(store):
                    if budget.reached(store):
                        return _Outcome(run_id=out.run_id, stop=budget.stop(store), cause={"kind": "spend_cap"})
                    return _Outcome(
                        run_id=out.run_id,
                        stop=f"Searching first would make this cost about {usd(again)}, above the amount you allowed. "
                        "Hand in less, or raise the amount in Settings, AI spending.",
                    )
            result = _call(
                store,
                router,
                task,
                out,
                request_id,
                tier,
                data_level,
                use,
                content,
                independent,
                offline_known,
                budget,
                unpriced_ok,
                step,
            )
            if result is None and first is not None and not out.abandoned:
                return first
            if result is None:
                return _Outcome(
                    changeset=out.changeset,
                    problems=out.problems,
                    run_id=out.run_id,
                    stop=out.stop,
                    cause=out.cause,
                    retry=out.retry,
                    searched=True,
                )
            if _closed(store, request_id):
                return _Outcome(run_id=out.run_id, abandoned=True)
        out.searched = searches > 0
        ctx.searched = out.searched
        trail.keep(result.text)
        if result.refused and first is not None:
            return first
        if result.refused:
            return _Outcome(run_id=out.run_id, stop=_refused(store, out.run_id, result.refusal or ""))
        if draft is not None:
            try:
                text, stop = _drafted(
                    router,
                    task,
                    result,
                    request_id,
                    tier,
                    data_level,
                    use,
                    content,
                    independent,
                    offline_known,
                    spend_limit=budget.limit(store) if budget is not None else None,
                    unpriced_ok=unpriced_ok,
                )
            except NetworkOffline:
                return _Outcome(run_id=out.run_id, stop=OFFLINE_WAITING, cause={"kind": "offline"})
            except AiError as err:
                if err.kind != "no_work":
                    raise
                return _Outcome(run_id=out.run_id, stop=NO_WORK, cause={"kind": "no_work"})
            if stop:
                return _Outcome(run_id=out.run_id, stop=stop, retry=stop.rstrip(".") if not text.strip() else None)
            from engine.texts import AnchorProblem, parse_anchored, splice_after, splice_span, split_questions

            mapping: list = []
            asked: list[str] = []
            try:
                if draft.get("questions"):
                    text, asked = split_questions(text, draft["questions"])
                part = draft.get("part")
                if draft.get("anchors") is not None and part:
                    start, end = part["first"], part["last"]
                    revised, span_map = parse_anchored(text, draft["anchors"][start - 1 : end], start)
                    text, mapping = splice_span(draft["base_text"], draft["units"], start, end, revised, span_map)
                elif draft.get("anchors") is not None:
                    text, mapping = parse_anchored(text, draft["anchors"])
                elif part:
                    added = len(draft["split"](text)) if text.strip() else 0
                    text, mapping = splice_after(draft["base_text"], draft["units"], part["after"], text, added)
            except AnchorProblem as err:
                trail.turned_down([f"The draft didn't follow the format asked for: {err}."], ["draft-format"])
                if not last:
                    why = f"Your draft doesn't follow the format asked for: {err}. Write it all again."
                    task = replace(task, request=shown + "\n\n" + why)
                    continue
                return _Outcome(
                    run_id=out.run_id, stop=f"The draft didn't follow the format asked for: {err}.", escalate=True
                )
            changeset = _draft_changeset(
                action_work.filed_on(store.read(), request_id, draft), text, out.run_id, mapping, asked
            )
            problems = check(changeset, ctx)
            _record_refusals(store, out.run_id, problems)
            out = _Outcome(
                changeset=changeset,
                problems=problems,
                run_id=out.run_id,
                searched=searches > 0,
                fallback=out.fallback,
            )
            if needs_another_round(problems, judgment_asked=judgment_asked):
                trail.turned_down(_reasons(problems), _checks(problems))
                if not last:
                    judgment_asked = judgment_asked or asks_judgment(problems)
                    task = replace(task, request=shown + "\n\n" + _answer_shown(changeset) + feedback(problems))
                    continue
                out.escalate = needs_escalation(problems)
            return out
        try:
            if search_request(result.text) is not None:
                raise Unreadable(
                    "it asks to search, and searching is over for this input. Answer now with the JSON object of ops"
                )
            greetings = language_words(cfg.language.secrets, "greeting_words") or ()
            changeset = parse(result.text, store.plugins.ops, greetings)
        except Unreadable as err:
            limit = task.max_output
            typed = _typed_tool_calls(result.text)
            trail.turned_down(
                [
                    TYPED_TOOLS_WHY
                    if typed
                    else UNREADABLE_CUT
                    if result.truncated
                    else f"The answer couldn't be read: {err}."
                ],
                ["typed-tool-calls" if typed else "cut-off" if result.truncated else "unreadable"],
            )
            if not last:
                why = (
                    TYPED_TOOLS
                    if typed
                    else f"Your previous answer was cut off at the output limit ({limit} tokens). Answer more briefly."
                    if result.truncated
                    else _unreadable_feedback(result.text, err)
                )
                task = replace(task, request=shown + "\n\n" + why)
                continue
            if first is not None:
                return first
            if result.truncated:
                stop = (
                    f"The assistant's answer was cut off at the output limit ({limit} tokens for this kind of work). "
                    "Raise the output limit for this kind of work in the AI settings, or hand in a shorter piece."
                )
                log.warning("Output limit reached; it is set at ai.tasks.%s.max_output", task.kind)
                return _Outcome(run_id=out.run_id, stop=stop)
            log.warning("The assistant's answer couldn't be read after a second try (%s)", type(err).__name__)
            content_log.keep("The assistant's answer couldn't be read after a second try", str(err))
            return _Outcome(run_id=out.run_id, stop=UNREADABLE, escalate=True, retry=UNREADABLE_WHY)
        if (
            task.kind == "notes"
            and (req := store.read().get("request", request_id)) is not None
            and request_learns(store, req.data)
        ):
            # The questions about unknown words are held to the words listed and the limits, and written the same way,
            # before the checks, so they never cost a fix round.
            changeset = new_terms.limit_questions(changeset, store, cfg, ctx.inputs)
        if learn.is_learning(task.kind):
            # Linked before the checks, so what the answer wrote there never costs a fix round.
            request = store.read().get("request", request_id)
            changeset = learn.link_signal(changeset, learn.signal_of(request.data) if request is not None else None)
            changeset = learn.keep_to_message(ws, store, cfg, changeset)
        # A word everybody knows is left out before the checks too, so it costs no fix round and leaves no line.
        changeset = common_words.without(changeset, store.read(), cfg, partial(_standing, store.read(), ctx))
        if previous_ops is not None and _ops_of(changeset) == previous_ops:
            trail.turned_down([SAME_ANSWER], ["same-answer"])
            if not last:
                task = replace(task, request=shown + "\n\n" + REPEATED)
                continue
            stop = "The assistant gave the same answer again after your note. Look at it with them."
            return _Outcome(run_id=out.run_id, stop=stop)
        if first is not None and first.changeset is not None:
            changeset = with_what_it_had(first.changeset, changeset)
        if fine and (lost := unexplained_drops(dropped_ops(fine, changeset), changeset)):
            trail.turned_down([f"{DROPPED_WHY}: {', '.join(lost)}."], ["dropped-ops"])
            # A return round that dropped an op which was fine is refused and sent back, never applied.
            if not last:
                task = replace(
                    task,
                    request=shown
                    + "\n\n"
                    + _answer_shown(changeset)
                    + wrong
                    + "\n"
                    + DROPPED.format(ops=", ".join(lost)),
                )
                continue
            return _Outcome(run_id=out.run_id, stop=DROPPED_STOP, escalate=True, retry=DROPPED_WHY)
        problems = check(changeset, ctx)
        _record_refusals(store, out.run_id, problems)
        out = _Outcome(
            changeset=changeset, problems=problems, run_id=out.run_id, searched=searches > 0, fallback=out.fallback
        )
        if needs_another_round(problems, judgment_asked=judgment_asked):
            trail.turned_down(_reasons(problems), _checks(problems))
            if not last:
                judgment_asked = judgment_asked or asks_judgment(problems)
                only_unsaid = {p.check for p in problems if p.severity in ("refuse", "return")} <= UNSAID
                first = replace(out) if only_unsaid and changeset.ops else None
                fine, wrong = fine_ops(changeset, problems), feedback(problems)
                keep = (
                    KEEP.format(ops=", ".join(sorted({str(json.loads(t).get("op", "an op")) for t in fine})))
                    if fine
                    else ""
                )
                task = replace(
                    task, request=shown + "\n\n" + _answer_shown(changeset) + wrong + ("\n" + keep if keep else "")
                )
                continue
            out.escalate = needs_escalation(problems)
        elif judgment_asked and still_netted(problems):
            # A net on the person's own note went back once and the answer still misses it: the stronger model is asked
            # once, and its answer stands.
            out.escalate = True
        return out
    return out


#: The failures of a run that are tried again by themselves: no usable answer, or the call itself failed. A limit, a
#: refused key and a refusal are not: they need the account or the person. Nor is an account too slow to answer: the
#: router already gave the work to the next account in line, and the same account with the same wait would be slow
#: again (each try of a paid account may be charged).
RETRIED = ("invalid_output", "no_output", "provider_down", "other")


def too_slow(cfg: Config | None, err: AiError) -> str:
    """What a request stops on when its account was too slow to answer: that the account was slow, with the reason,
    and what the person can do, which is to give the account longer only where that would have helped. It never blames
    the size of what was handed in."""
    from engine.sides import word

    reason = provider_reason(err.detail)
    key = "stop.too_slow" if err.longer_helps else "stop.too_slow_connection"
    return word(cfg, key).format(why=f" ({reason})" if reason else "")


UNREADABLE_WHY = "The assistant's answer wasn't in the form this work needs"
#: What a request waits on when the assistant's answer wasn't in the form the work needs, even when asked again.
UNREADABLE = "The assistant's answer wasn't in the form this work needs, even when asked again."
#: What a request waits on while no AI account can be reached for want of a network connection.
OFFLINE_WAITING = "Waiting for an internet connection"
NO_ACCOUNT_WAITING = "Waiting for an AI account"
#: What a request waits on after a run that did no work, and what it says when run after run did none.
NO_WORK = "The AI program started but did no work"
NO_WORK_STOPPED = (
    "The AI program started {times} times and did no work each time. It may be signed out, or the computer kept "
    "being cut off. Check the account on the AI accounts screen, then try again."
)
#: What a request waits on when a call couldn't be noted in the app's own folder, and what it says after several times.
NOT_NOTED = "No AI call started: the app couldn't write to its own folder to keep track of what the call might cost"
NOT_NOTED_STOPPED = (
    "No AI call started, {times} times: the app couldn't write to its own folder. Check that the disk has room, then "
    "try again."
)
#: What a run waits on while the workspace has no person set; the setup step that names them clears it.
SAY_WHO_FIRST = "Say who you are first"
UNPRICED_GO = "Its price isn't known on this account. Waiting for you to start it."
#: What a run waits on until the person's first go in the workspace; Today gathers every such request into one line.
FIRST_GO = "Waiting for you to start the assistant."


def waits_on_first_go(request: dict) -> bool:
    """Whether a request's data says it waits for the person's first go."""
    return (
        request["state"] == "needs_you" and request.get("approval") == "required" and request.get("waiting") == FIRST_GO
    )


def shown_waiting(request: dict, cfg: Any) -> str | None:
    """What a request's row says it waits on. Work waiting for the first go says it waits for an AI account while the
    person has none of their own (the built-in stand-in counts as none), since Start can't be offered until there is
    one: the line on Today asks for the account, never for a Start that isn't there."""
    from engine.ai.smoke import no_own_account

    if waits_on_first_go(request) and no_own_account(cfg):
        return NO_ACCOUNT_WAITING
    return request.get("waiting")


CONTINUE = (
    "Your answer was cut off at the output limit. Here is what you wrote so far:\n<so-far>\n{text}\n</so-far>\n"
    "Write only what comes next, starting exactly where it stops, with nothing before it."
)


def _drafted(
    router: Router,
    task: AiTask,
    result: object,
    request_id: str,
    tier: str,
    data_level: str,
    use: str | None,
    content: frozenset[str],
    independent: Independence | None = None,
    offline_known: bool = False,
    *,
    spend_limit: float | None = None,
    unpriced_ok: bool = True,
) -> tuple[str, str | None]:
    """A draft's text from a prose answer: one surrounding code fence removed, and an answer cut off at the output
    limit continued once. Returns the text and, when it can't be finished, why the person is needed. A continuation
    that finds no network, or does no work, raises that error: the request waits, as for any call. The continuation
    is held to what is left of the request's allowed amount (`spend_limit`), as every other call of the request is."""
    text = _unfenced(result.text)
    if not text.strip():
        return "", "The assistant's draft came back empty."
    if is_data(text):
        return "", "Couldn't draft this: the assistant's answer wasn't plain writing."
    if result.truncated:
        more_task = replace(task, request=task.request + "\n\n" + CONTINUE.format(text=text))
        try:
            more, _choice, _run = router.call(
                more_task,
                request_id=request_id,
                tier=tier,
                data_level=data_level,
                use=use,
                content=content,
                independent=independent,
                offline_known=offline_known,
                spend_limit=spend_limit,
                unpriced_ok=unpriced_ok,
            )
        except (AiError, BudgetReached, NoProvider) as err:
            if isinstance(err, NetworkOffline) or (isinstance(err, AiError) and err.kind == "no_work"):
                raise
            return text, f"The draft was cut off at the output limit and couldn't be continued ({err})."
        if more.refused or more.truncated:
            return text, (
                "The draft was cut off at the output limit twice. Raise the output limit for this kind of work in "
                "the AI settings, or ask for less at a time."
            )
        text = text + _unfenced(more.text)
    return text, None


def _unfenced(text: str) -> str:
    match = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n```\s*", text, re.S)
    return match.group(1) + "\n" if match else text


def _draft_changeset(
    draft: dict, text: str, run_id: str | None, mapping: list | None = None, questions: list[str] | None = None
) -> ChangesetIn:
    op = {
        "op": "text.draft",
        "record": {"kind": draft["kind"], "id": draft["id"]},
        "field": draft["field"],
        "text": text,
        "base": draft["base"],
        "run": run_id,
        "paragraph_map": mapping or [],
        "questions": questions or [],
    }
    return CHANGESET.validate_python({"summary": "A draft for your review.", "ops": [op]})


REPEATED = (
    "This answer is the same as the one the user sent back. The user's note in this request is an instruction: act on "
    "it. If the note shows the request was based on a misunderstanding, record what the user said instead of repeating."
)


DROPPED = (
    "Your corrected answer left out these ops, which had no problem: {ops}. A correction changes the ops that had "
    "problems and never drops one that was fine. Answer again with the complete JSON object: every op that had no "
    'problem exactly as before, and the corrected ones. If you left one out on purpose, name it in "omitted" with '
    "the reason."
)
#: Said with the first return round, so a correction knows from the start which ops it has to keep.
KEEP = (
    "These ops had no problem: {ops}. Answer with each of them exactly as it was, and only the others corrected. "
    'If you leave one out on purpose, name it in "omitted" with the reason.'
)
DROPPED_WHY = "The assistant's second answer left out part of its first"
DROPPED_STOP = "Nothing was applied: the assistant's second answer left out part of its first that was fine."


#: The most of an unreadable answer shown back to the assistant, in characters.
UNREADABLE_SHOWN = 20_000


def _unreadable_feedback(text: str, err: Any) -> str:
    """What an answer that couldn't be read goes back with. When it is a JSON object (one op broke the op reference),
    the answer is shown with the problem and the rest is kept as it was: a fresh call holds no earlier answer, so
    without it the assistant answers anew and may change ops that were right. Anything else is only told the
    problem."""
    told = f"Your previous answer couldn't be read: {err}."
    try:
        # Read as the answer itself was: inside a code fence or after a line of prose counts too.
        found = _json_object(text) if isinstance(text, str) else None
    except Unreadable:
        found = None
    shown = json.dumps(found, ensure_ascii=False) if isinstance(found, dict) else ""
    if not shown or len(shown) > UNREADABLE_SHOWN:
        return told + " Answer with only the JSON object."
    return (
        "Your previous answer (its ops are numbered from 0):\n"
        + shown
        + "\n\n"
        + told
        + " Correct only what the problem names, keep every other op exactly as it was, and answer with only the "
        "complete JSON object."
    )


def _answer_shown(changeset: Any) -> str:
    """The answer a fix round is about, as the assistant gave it, so the notes on its ops (by number) and the ones to
    keep exactly as they were can be read against it: a fix round starts a fresh call, which holds no earlier answer."""
    answer = json.dumps(changeset.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
    return "Your previous answer (its ops are numbered from 0):\n" + answer + "\n\n"


def _op_text(op: Any) -> str:
    return json.dumps(op.model_dump(mode="json", exclude_none=True), sort_keys=True)


def fine_ops(changeset: ChangesetIn, problems: list[Problem]) -> list[str] | None:
    """The ops of an answer that had no problem needing another round, as the text each is compared by. None when a
    problem names no op, because then which op failed isn't known and the next answer may change any of them."""
    returned = [p for p in problems if p.severity in ("refuse", "return")]
    if any(p.op is None for p in returned):
        return None
    failing = {p.op for p in returned}
    return [_op_text(op) for index, op in enumerate(changeset.ops) if index not in failing]


def dropped_ops(fine: list[str], changeset: ChangesetIn) -> list[str]:
    """The names of the ops in `fine` that the new answer doesn't carry unchanged, each counted as often as it was."""
    held = Counter(_op_text(op) for op in changeset.ops)
    lost = []
    for text in fine:
        if held[text] > 0:
            held[text] -= 1
        else:
            lost.append(str(json.loads(text).get("op", "an op")))
    return lost


#: The checks that send an answer back for something it doesn't say, with nothing wrong in what it does.
UNSAID = frozenset({"question-unanswered"})


def with_what_it_had(first: ChangesetIn, second: ChangesetIn) -> ChangesetIn:
    """The second answer with what it left out of the first, which went back only to be told more: nothing the
    assistant got right is lost with no word. An op the second gives in other words (one of the same name that the
    first didn't have), or names in `omitted`, isn't added again; neither is anything when the ops name each other by
    their place."""
    had, now = [_op_text(op) for op in first.ops], Counter(_op_text(op) for op in second.ops)
    new = [op for op in second.ops if _op_text(op) not in had]
    reworded = Counter(op.op for op in new) + Counter(entry.op for entry in second.omitted)
    missing = []
    for text, op in zip(had, first.ops, strict=True):
        if now[text] > 0:
            now[text] -= 1
        elif reworded[op.op] > 0:
            reworded[op.op] -= 1
        else:
            missing.append(op)
    if not missing or any(referenced(json.loads(_op_text(op))) for op in [*first.ops, *second.ops]):
        return second
    return second.model_copy(update={"ops": [*missing, *second.ops]})


def unexplained_drops(lost: list[str], changeset: ChangesetIn) -> list[str]:
    """The dropped ops the answer doesn't explain: each entry of `omitted` (an op's name and a reason) covers one
    dropped op of that name, and nothing else covers a drop."""
    left = list(lost)
    for entry in changeset.omitted:
        if entry.op in left:
            left.remove(entry.op)
    return left


def _ops_of(changeset: ChangesetIn) -> str:
    return json.dumps([op.model_dump(mode="json", exclude_none=True) for op in changeset.ops], sort_keys=True)


def _previous_ops(store: Store, previous: str | None) -> str | None:
    """The ops of the answer the PM sent back, to refuse the same answer again."""
    old = store.read().get("request", previous) if previous else None
    cs = store.read().get("changeset", old.data["changeset"]) if old and old.data.get("changeset") else None
    if cs is None:
        return None
    return json.dumps([o["op"] for o in cs.data["ops"]], sort_keys=True)


REFUSED = "The AI account refused this under its own rules"


def _refused(store: Store, run_id: str | None, reason: str) -> str:
    """Why a refused request waits: the provider's reason and what the refused run cost, and what the person can do."""
    run = store.read().get("run", run_id) if run_id else None
    cost = run.data.get("cost_usd") if run else 0.0
    said = provider_reason(reason)
    why = f" ({said})" if said else ""
    spent = f" It cost {usd(cost)}." if cost else ""
    return f"{REFUSED}{why}.{spent} Pick another account to try it, change the request, or set it aside."


_PLAIN_FAILURE = {
    "rate_limited": "The AI account is rate limited",
    "quota": "The AI account is out of credit",
    "auth": "The AI account refused the key",
    "no_key": "The AI account's key wasn't found",
    "unsupported": UNSUPPORTED_PLAIN,
    "timeout": "The AI account was too slow to answer",
    "provider_down": "The AI service is down",
    "offline": "There is no network connection to the AI account",
    "certificate": CERTIFICATE_PLAIN,
    "invalid_output": "The AI account's answer couldn't be read",
    "no_output": "The AI account finished without giving an answer",
    "no_work": NO_WORK,
    "no_allowed_model": NO_ALLOWED_MODEL_PLAIN,
    "too_long": TOO_LONG_PLAIN,
}
#: Failures whose plain words say it all: the service's raw words are not added to them.
_PLAIN_ONLY = frozenset({"no_work", "quota", "unsupported", "no_allowed_model", "certificate", "too_long"})


def failure_in_words(err: AiError) -> str:
    """A failed call in a few plain words: what happened and the provider's own reason, if it gave one."""
    reason = "" if err.kind in _PLAIN_ONLY else provider_reason(err.detail)  # a banner is never the reason given
    return _PLAIN_FAILURE.get(err.kind, "The AI call failed") + (f" ({reason})" if reason else "")


def _ai_failure(err: AiError) -> str:
    plain = _PLAIN_FAILURE.get(err.kind, "The AI call failed")
    when = f"; it can try again in {int(err.retry_after)} seconds" if err.retry_after else ""
    reason = "" if err.kind in ("no_work", "certificate") else provider_reason(err.detail)
    why = f" ({reason})" if reason else ""
    if err.kind == "certificate":  # this computer's trust, not the account: checking the account doesn't help
        return f"{plain}. {CERTIFICATE_ADVICE}."
    if err.kind == "too_long" and err.hint:  # the account works; this request is longer than its model holds
        return f"{plain}. {err.hint.rstrip('.')}, or let another account take this work, then try again."
    if err.kind == "no_allowed_model":  # the service's own words may name the model, so they are not shown
        return f"{plain}. {NO_ALLOWED_MODEL_ADVICE} on the AI accounts screen, then try again."
    if err.kind == "unsupported":  # signing in again does not help, so there is no hint to follow and no "try again"
        return f"{plain}{why}. {UNSUPPORTED_ADVICE}."
    if err.hint:
        signed_out = "The AI account isn't signed in" if err.kind == "auth" else plain
        return f"{signed_out}{when}{why}. {err.hint.rstrip('.')}, then try again."
    return f"{plain}{when}{why}. Check the account on the AI accounts screen, then try again."


def _identity_cause(err: Exception) -> dict | None:
    """When a stop is that an agent account's sign-in changed or isn't set for the material's level: the account, why
    and the level, for the line on Today and for letting the work go once the person has answered."""
    if isinstance(err, IdentityHeld):
        return {"kind": "identity", "account": err.account, "why": err.why, "level": err.level}
    return None


def _no_account_cause(err: Exception) -> dict | None:
    """When a stop is that the kind of work has no AI account, or that accounts exist and none fits: the cause, so its
    stopped items with the same reasons are one line."""
    if isinstance(err, NoProvider) and err.no_account:
        return {"kind": "no_account"}
    return {"kind": "no_fit"} if isinstance(err, NoProvider) and err.none_fits else None


def _data_level_cause(err: Exception) -> dict | None:
    """When a stop is only that no account may see the material's level: that level and the accounts that would take
    it if allowed."""
    if isinstance(err, NoProvider) and err.level and err.blocked:
        return {"kind": "data_level", "level": err.level, "accounts": list(err.blocked)}
    return None


def _is_closed(request: Any) -> bool:
    return request is None or bool(request.data.get("superseded_by")) or request.data["state"] in ("done", "review")


def _set(store: Store, request_id: str, **changes: object) -> bool:
    """Write what a run says of its request. One that was removed, finished or replaced meanwhile is left as it is:
    looked at in the same transaction, so nothing brings it back. Returns whether it was written."""
    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        if _is_closed(cur):
            return False
        tx.update("request", request_id, changes, _ENGINE, read_version=cur.version)
        return True


def take_up(store: Store, request_id: str, **more: object) -> bool:
    """Mark a request as with the assistant. False, with nothing written, when the person removed it, or another took
    its place, since it was read: taking it up and removing it can't both win."""
    return _set(store, request_id, state="running", waiting="With the assistant now", cause=None, **more)


#: The requests a call is being made for right now, by workspace. One that waits for the network goes on saying so,
#: with nothing written, until its call has reached an account, so its state alone can't say that it is on its way.
_SENDING: Counter[tuple[str, str]] = Counter()
_SENDING_LOCK = threading.Lock()


@contextmanager
def sending(store: Store, request_id: str) -> Iterator[bool]:
    """Around one call for a request: whether it may be made, which it may not once the request was removed, finished
    or replaced. Decided in a transaction, as removing it is, so exactly one of the two comes first; while the call is
    made `being_sent` says so and the request can't be removed."""
    with sending_all(store, [request_id]) as ours:
        yield request_id in ours


@contextmanager
def sending_all(store: Store, request_ids: Iterable[str]) -> Iterator[set[str]]:
    """The same around one call that several requests share: those it may be made for. The others are left out of it."""
    with store.transaction(notify=False) as tx:
        path = tx.path
        ours = {r for r in request_ids if not _is_closed(tx.get("request", r))}
        with _SENDING_LOCK:
            _SENDING.update((path, r) for r in ours)
    try:
        yield ours
    finally:
        with _SENDING_LOCK:
            for request_id in ours:
                key = (path, request_id)
                _SENDING[key] -= 1
                if not _SENDING[key]:
                    del _SENDING[key]


def being_sent(tx: Any, request_id: str) -> bool:
    """Whether a call for this request is under way, asked inside the transaction that would remove it."""
    with _SENDING_LOCK:
        return (tx.path, request_id) in _SENDING


#: How many waiting requests one write of `hold_unserved` marks, so a long line never holds other writes up for long.
UNSERVED_AT_ONCE = 500


def hold_unserved(store: Store, cfg: Config, request_id: str, waiting: str, cause: dict, attempts: int) -> int:
    """A try found no AI account for its kind of work: the request waits for one, and so does every other request of
    that kind in line, with the same cause and words, instead of each being tried in turn to learn the same thing. A
    request with an account picked for it, an answer kept to be applied, or a wait of its own is left as it is, and so
    is mail still to be sorted while an account does the sorting; so are all of them while some routing rule sends that
    kind of work to an account. Adding an account lets them go (`worker.release_paused`). Returns how many others were
    marked."""
    _set(store, request_id, state="queued", waiting=waiting, cause=cause, attempts=attempts)
    view = store.read()
    task = view.get("request", request_id).data["task"]
    if not unserved(cfg, store.plugins, task):
        return 0
    from engine import mail_sorting

    sorts = cfg.watch.sorting == "ai" and not unserved(cfg, store.plugins, mail_sorting.KIND)

    def alike(data: dict) -> bool:
        if sorts and data.get("sort_pending"):
            return False
        held = data.get("use") or data.get("held_answer") or data.get("cause") or data.get("superseded_by")
        return data["state"] == "queued" and not held

    others = [r.id for r in view.find("request", {"state": "queued", "task": task}) if alike(r.data)]
    marked = 0
    for start in range(0, len(others), UNSERVED_AT_ONCE):
        with store.transaction() as tx:
            for other in tx.get_many("request", others[start : start + UNSERVED_AT_ONCE]).values():
                if alike(other.data):
                    changes = {"waiting": waiting, "cause": cause}
                    tx.update("request", other.id, changes, _ENGINE, read_version=other.version)
                    marked += 1
    return marked


def is_waiting_for_network(request: dict) -> bool:
    """Whether a request is queued only because no network connection could be made, with when it first found none."""
    cause = request.get("cause") or {}
    return (
        request.get("state") == "queued"
        and not request.get("dismissed")
        and cause.get("kind") == "offline"
        and bool(cause.get("since"))
    )


def _closed(store: Store, request_id: str) -> bool:
    """Whether a request no longer needs anything from the assistant: it was replaced by a later attempt, it applied
    and awaits review, or it is finished."""
    return _is_closed(store.read().get("request", request_id))


def _applied_something(store: Store, changeset_id: str) -> bool:
    cs = store.read().get("changeset", changeset_id)
    return cs is not None and any(o["status"] == "applied" for o in cs.data["ops"])


#: Why an item an earlier attempt proposed is no longer open.
SUPERSEDED = "A later try at the same request replaced this."


def earlier_attempts(store: Store, request_id: str) -> list[str]:
    """The requests this one redoes, nearest first: each names the one before it as `previous`."""
    reader = store.read()
    found: list[str] = []
    current = reader.get("request", request_id)
    while current is not None and current.data.get("previous") and current.data["previous"] not in found:
        found.append(current.data["previous"])
        current = reader.get("request", current.data["previous"])
    return found


def retire_earlier_attempts(store: Store, request_id: str) -> list[str]:
    """A request applied: the attempts before it (the requests it redoes, by `previous`) are retired. Each is done and
    names this request as its replacement, so its Today lines and stopped state close and a try queued for it never
    runs; the items it left waiting (held changes, the questions asked to place them, proposals and reports not yet
    reviewed) are closed. What the earlier attempts applied stays. Returns the requests retired."""
    earlier = earlier_attempts(store, request_id)
    if not earlier:
        return []
    ids = set(earlier)
    with store.transaction() as tx:
        for rid in earlier:
            cur = tx.get("request", rid)
            if cur is None:
                continue
            changes: dict[str, object] = {
                "superseded_by": request_id,
                "waiting": None,
                "cause": None,
                "stopped_answer": None,
            }
            if cur.data["state"] != "done":
                changes["state"] = "done"
            tx.update("request", rid, changes, _ENGINE, read_version=cur.version)
            tx.redact_ledger("request", rid, ["stopped_answer"])
        for cs in tx.list("changeset"):
            if cs.data["request"] in ids:
                close_held_in(tx, cs)
        for kind, open_status in (("setting_proposal", "open"), ("report", "draft")):
            for record in tx.list(kind):
                if record.data["request"] in ids and record.data["status"] == open_status:
                    tx.update(kind, record.id, {"status": "dismissed"}, _ENGINE, read_version=record.version)
    _record_resolution(store, request_id, earlier)
    return earlier


def _record_resolution(store: Store, request_id: str, earlier: list[str]) -> None:
    """When a redo added no question and named an already open one as covering what a send back corrected, set that
    question's id on the correction's signal (`resolved_by`), so what it resolved is data, not only words."""
    reader = store.read()
    request = reader.get("request", request_id)
    redo = reader.get("changeset", request.data.get("changeset") or "") if request is not None else None
    if redo is None:
        return
    applied = [o for o in redo.data["ops"] if o.get("status") == "applied"]
    if any((o.get("op") or {}).get("op") == "question.add" for o in applied):
        return
    covering = [
        q
        for o in applied
        if (o.get("op") or {}).get("op") == "note" and (q := (o["op"] or {}).get("question"))
        for found in [reader.get("question", q)]
        if found is not None and found.data["status"] == "open"
    ]
    if not covering:
        return
    earlier_changesets = [cs.id for request in earlier for cs in reader.find("changeset", {"request": request})]
    with store.transaction() as tx:
        for sig in (s for cs in earlier_changesets for s in tx.find("signal", {"kind": "sent_back", "changeset": cs})):
            d = sig.data
            if d.get("corrected") and not d.get("resolved_by") and covering[0] not in d["corrected"]:
                tx.update("signal", sig.id, {"resolved_by": covering[0]}, _ENGINE, read_version=sig.version)


def close_held_in(tx: Tx, cs: Stored, why: str = SUPERSEDED) -> None:
    """Refuse the held items of a changeset, with why, and drop the open questions asked to place them."""
    ops = cs.data["ops"]
    held = [o for o in ops if o["status"] == "held"]
    if not held:
        return
    for outcome in held:
        outcome["status"], outcome["reason"] = "refused", why
        qid = outcome.get("question")
        question = tx.get("question", qid) if qid else None
        if question is not None and question.data["status"] == "open" and question.data.get("kind") == "routing":
            tx.update("question", question.id, {"status": "dropped"}, _ENGINE, read_version=question.version)
    status = "applied" if any(o["status"] == "applied" for o in ops) else "rejected"
    tx.update("changeset", cs.id, {"ops": ops, "status": status}, _ENGINE, read_version=cs.version)


#: How the looks for the network spread out while there is none, as multiples of `dispatch.offline_check_seconds`.
NETWORK_LOOKS = (1, 2, 5)
#: The looks are never further apart than this, unless the setting itself is longer.
NETWORK_LOOK_AT_MOST = timedelta(minutes=5)


def network_wait(cfg: Config, looks: int) -> timedelta:
    """How long to wait before the network is looked for again, after this many looks in a row found none."""
    first = timedelta(seconds=cfg.dispatch.offline_check_seconds)
    spread = first * NETWORK_LOOKS[min(max(looks, 1), len(NETWORK_LOOKS)) - 1]
    return min(spread, max(first, NETWORK_LOOK_AT_MOST))


def wait_for_network(
    store: Store, cfg: Config, request_id: str, now: datetime, since: object = None, attempts: int | None = None
) -> None:
    """Queue a request that found no network. It says why, since when and until when it is looked at again; `retries`
    is left as it was, so being offline never uses up the tries a failing service gets, and `attempts` goes back to
    what it was before the look (a run that found no network is no attempt). A request that says so already is left as
    it is: only when it is looked at next has changed, which whoever runs it keeps (`network_wait`)."""
    started = since if isinstance(since, str) else now.isoformat()
    current = store.read().get("request", request_id)
    if current is not None and is_waiting_for_network(current.data) and current.data["cause"]["since"] == started:
        return None
    at = now + network_wait(cfg, 1)
    longest = round(network_wait(cfg, len(NETWORK_LOOKS)).total_seconds() / 60) or 1
    began = datetime.fromisoformat(started)
    _set(
        store,
        request_id,
        state="queued",
        waiting=(
            f"{OFFLINE_WAITING} since {when_text(cfg, began, now)}. Checking again by itself, "
            + (f"at most {longest} minutes apart." if longest > 1 else "every minute.")
        ),
        cause={"kind": "offline", "since": started, "until": at.isoformat()},
        **({} if attempts is None else {"attempts": attempts}),
    )
    return None


def process_through_outage(
    ws: Workspace,
    store: Store,
    cfg: Config,
    router: Router,
    request_id: str,
    *,
    now: datetime | None = None,
    notice: Callable[[str], None] | None = None,
    pause: Callable[[float], None] = time.sleep,
) -> str | None:
    """`process` for a caller that runs one request at a time and waits for it (the evaluation): a run that finds no
    network leaves the request in the wait `wait_for_network` records, with no try used, so this says it is waiting,
    pauses (`network_wait`), and runs it again, until the network is back or the request ends some
    other way. Returns what `process` does."""
    looks = 0
    while True:
        when = now or datetime.now(UTC)
        done = process(ws, store, cfg, router, request_id, now=when)
        found = store.read().get("request", request_id)
        if done is not None or found is None or not is_waiting_for_network(found.data):
            if looks and notice is not None and done is not None:
                notice("the network is back; going on")
            return done
        looks += 1
        seconds = network_wait(cfg, looks).total_seconds()
        if notice is not None:
            notice(f"waiting for the network (no try is used); looking again in {seconds:.0f}s")
        pause(seconds)


def wait_after_no_work(
    store: Store,
    cfg: Config,
    request_id: str,
    now: datetime,
    before: dict,
    attempts: int | None = None,
    not_noted: bool = False,
) -> None:
    """A run did no work (a program that only printed a banner, or a call cut off by the computer sleeping). It is no
    attempt and no automatic retry: `attempts` and `retries` stay as they were. The request waits, with a wait that
    doubles for each such run in a row, and runs again by itself; after `dispatch.no_work_tries` in a row the person
    is told, in plain words that never quote the program's banner."""
    idle = (before.get("idle") or 0) + 1 if before.get("kind") == "retry" else 1
    changes: dict[str, object] = {} if attempts is None else {"attempts": attempts}
    if idle > cfg.dispatch.no_work_tries:
        _set(store, request_id, **changes)
        needs_you(store, request_id, (NOT_NOTED_STOPPED if not_noted else NO_WORK_STOPPED).format(times=idle - 1))
        return None
    at = now + timedelta(seconds=cfg.dispatch.retry_wait_seconds * 2 ** (idle - 1))
    _set(
        store,
        request_id,
        state="queued",
        waiting=f"{NOT_NOTED if not_noted else NO_WORK}. Trying again at {when_text(cfg, at, now)}.",
        cause={"kind": "retry", "until": at.isoformat(), "idle": idle},
        **changes,
    )
    return None


def _period_end(router: Router, period: str) -> datetime:
    """When the daily or monthly spending period that refused a run ends: the person's next midnight or month."""
    span = spending.period(router.cfg, router.now())
    return span.next_month if period == "month" else span.next_day


def _leaves_as_is(store: Store, request_id: str, outcome: _Outcome) -> bool:
    """Whether work that stopped ends there with nothing for the person: the look at repeated facts, when the assistant
    was reached and its answer couldn't be used. The facts stay as they are, which needs nobody. A stop that is about
    an account or a limit is the person's to clear, as for any work."""
    run = store.read().get("run", outcome.run_id) if outcome.run_id else None
    answered = run is not None and run.data.get("error_kind") in (None, "invalid_output", "no_output")
    return answered and outcome.cause is None and _request_data(store, request_id).get("task") == facts_tidy.TASK


def stop_or_retry(store: Store, cfg: Config, request_id: str, outcome: _Outcome, now: datetime) -> None:
    """A run that ended without a changeset. One that gave no usable answer, or failed in a way another try may
    clear, is queued again after a wait that doubles each time, up to `dispatch.retries`; after that, or for any
    other stop, the person is needed, with why. Nothing is retried in a loop: each try waits for its time."""
    tries = store.read().get("request", request_id).data.get("retries", 0)
    limit = cfg.dispatch.retries
    if outcome.retry and tries < limit:
        at = now + timedelta(seconds=cfg.dispatch.retry_wait_seconds * 2**tries)
        why = (
            f"{outcome.retry.rstrip('.')}. Trying again at {when_text(cfg, at, now)} (try {tries + 2} of {limit + 1})."
        )
        _set(
            store,
            request_id,
            state="queued",
            retries=tries + 1,
            waiting=why,
            cause={"kind": "retry", "until": at.isoformat()},
        )
        return None
    if _leaves_as_is(store, request_id, outcome):
        return facts_tidy.close(store, request_id, facts_tidy.LEFT)
    stop = outcome.stop or "The assistant couldn't finish this."
    if outcome.retry and limit:
        stop = f"Tried {tries + 1} times without a usable answer. {stop}"
    return needs_you(store, request_id, stop, cause=outcome.cause)


def too_long_text(store: Store, cfg: Config, request: dict, chars: int) -> str:
    """Why an input too long for one call is not read, worded for what it is: text the person pasted, or anything else
    handed in (a file, their own note), with its size and the limit."""
    from engine.sides import word

    saved = store.read().get("source", request["source"]) if request.get("source") else None
    what = "pasted" if saved is not None and saved.data.get("kind") == "pasted" else "other"
    return word(cfg, f"input.too_long.{what}").format(chars=f"{chars:,}", limit=f"{cfg.dispatch.max_input_chars:,}")


def needs_you(store: Store, request_id: str, why: str, cause: dict | None = None) -> None:
    """Stop a request for the person, with why in plain words and, when the screen can offer an action that clears it,
    the cause. A request that is closed or was replaced by a later attempt is not stopped again. One that reached
    the amount it may spend waits for another go, which covers a fresh amount."""
    if _closed(store, request_id):
        return None
    if cause is not None and cause.get("kind") == "spend_cap":
        _set(store, request_id, state="needs_you", waiting=why, approval="required", spend_cap_usd=None)
        return None
    _set(store, request_id, state="needs_you", waiting=why, cause=cause)
    return None


def about(low: float, high: float | None, account: str | None = None) -> str:
    """A request's cost in words: one figure when the high one adds nothing, else the range, and the account it is
    priced on when that isn't the one the person set first for the work."""
    on = f" on {account}" if account else ""
    if high is None or round(high, 2) <= round(low, 2):
        return f"About {usd(low)}{on}."
    return f"About {usd(low)}{on}, at most {usd(high)}."


def _named_account(cfg: Config, tier: str, account: Any, use: str | None) -> str | None:
    """The name of the account an estimate is priced on, when it isn't the one the tier names first (the first
    account's model couldn't hold the packet, say) and the person didn't pick it themselves; else None."""
    if account is None or use is not None:
        return None
    first = cfg.ai.tiers.get(tier)
    if first is None or f"{account.provider}/{account.model_key}" == first.use:
        return None
    settings = cfg.ai.providers.get(account.provider)
    return (settings.label if settings is not None and settings.label else account.provider) or None


#: How many times a go is written again when another write got in between (the reading's own writes, the worker).
GO_TRIES = 5


def grant_first_go(store: Store, unsorted: set[str] | frozenset[str] = frozenset()) -> int:
    """The person's first go: every request waiting on it is approved and queued. `unsorted` are the requests whose
    mail was never sorted: each queued one of them is marked `sort_pending`, so the worker sorts it under this go
    before it runs. A write that clashes with another is made again, never shown. Returns how many were."""
    ctx = WriteContext(actor="pm", trust="trusted", op="request.first_go")
    for attempt in range(GO_TRIES):
        started = 0
        try:
            with store.transaction() as tx:
                for req in tx.list("request"):
                    if waits_on_first_go(req.data):
                        changes: dict[str, Any] = {"approval": "granted", "state": "queued", "waiting": None}
                        if req.id in unsorted:
                            changes["sort_pending"] = True
                        tx.update("request", req.id, changes, ctx, read_version=req.version)
                        started += 1
                    elif req.id in unsorted and req.data["state"] == "queued" and not req.data.get("sort_pending"):
                        tx.update("request", req.id, {"sort_pending": True}, ctx, read_version=req.version)
            return started
        except ConflictError:
            if attempt == GO_TRIES - 1:
                raise
    return 0


def requeue_waiting_for_person(store: Store) -> int:
    """Queue again every request that waited for the workspace to have a person, now that one is set. Returns how
    many."""
    queued = 0
    with store.transaction() as tx:
        for req in tx.list("request"):
            cause = req.data.get("cause") or {}
            if req.data["state"] == "needs_you" and not req.data.get("dismissed") and cause.get("kind") == "no_person":
                tx.update(
                    "request",
                    req.id,
                    {"state": "queued", "waiting": "With the assistant, next in line", "cause": None},
                    _ENGINE,
                    read_version=req.version,
                )
                queued += 1
    return queued


def retry(store: Store, request_id: str, use: str | None = None) -> None:
    """Queue a request that stopped (an AI account problem, an unreadable answer, a refusal) to be processed again,
    optionally on an account the person picked (`use`, a "provider/model" from the AI settings)."""
    if use is not None:
        from engine.ai.router import accounts

        cfg = store.plugins.cfg
        req = store.read().get("request", request_id)
        if req is None or use not in accounts(cfg, _data_level(store, req.data), content_levels(store, req.data)):
            raise ValueError(f"{use} isn't an account set up for this kind of material")
    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        if cur.data.get("approval") == "required":
            from engine.stages import wording

            raise ValueError(wording(store.plugins.cfg, "retry_blocked"))
        if cur.data["state"] not in ("needs_you", "failed"):
            raise ValueError("this isn't waiting on you")
        changes: dict[str, object] = {
            "state": "queued",
            "waiting": "With the assistant, next in line",
            "cause": None,
            "retries": 0,
        }
        if use is not None:
            changes["use"] = use
        tx.update("request", request_id, changes, _ENGINE, read_version=cur.version)


_PM_DISMISS = WriteContext(actor="pm", trust="trusted", op="request.dismiss")


def dismiss(store: Store, request_id: str, read_version: int) -> None:
    """Set aside a request that stopped, waits for a go on its cost, or still waits its turn, so it no longer needs
    attention and never runs. A stage task waiting for a go keeps its Go; a request the assistant is working on is
    left to finish. The answer kept of a try that stopped goes with it; an Undo brings the request back with why each
    round was turned down, without that answer."""
    from engine.stages import wording

    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        if cur is None:
            raise ValueError("this request doesn't exist")
        if cur.data["state"] == "running" or being_sent(tx, request_id):
            raise StoreError(wording(store.plugins.cfg, "request_started"))
        if cur.version != read_version:
            raise StoreError(wording(store.plugins.cfg, "request_changed"))
        if cur.data.get("stage_start") and cur.data.get("approval") == "required":
            raise ValueError("this can't be dismissed")
        if cur.data["state"] not in ("needs_you", "failed", "queued"):
            raise ValueError("this can't be dismissed")
        tx.update(
            "request",
            request_id,
            {"state": "done", "dismissed": True, "dismissed_from": cur.data["state"], "stopped_answer": None},
            _PM_DISMISS,
            read_version=cur.version,
        )
        tx.redact_ledger("request", request_id, ["stopped_answer"])


def undismiss(store: Store, request_id: str, read_version: int) -> None:
    """Put a dismissed request back in the state it had."""
    from engine.stages import wording

    with store.transaction() as tx:
        cur = tx.get("request", request_id)
        if cur is None:
            raise ValueError("this request doesn't exist")
        if cur.version != read_version:
            raise StoreError(wording(store.plugins.cfg, "request_changed"))
        if not cur.data.get("dismissed"):
            raise ValueError("this wasn't dismissed")
        tx.update(
            "request",
            request_id,
            {"state": cur.data.get("dismissed_from") or "needs_you", "dismissed": False, "dismissed_from": None},
            _PM_DISMISS,
            read_version=cur.version,
        )


# ---- review ----------------------------------------------------------------------------------------------------------

_PM = WriteContext(actor="pm", trust="trusted", op="review")


def _nothing_to_do(request: dict, kind_name: str, changeset: ChangesetIn, problems: list) -> bool:
    """Whether an input the assistant read gave nothing to record and nothing to ask: no op, no question, no note of
    what it lacked. Such a read closes by itself; the person's own notes and the assistant's own learning tasks
    never do."""
    if not request.get("source") or request.get("origin") == "pm" or learn.is_learning(kind_name):
        return False
    if kind_name == follow_on.TASK:
        return False
    return not (changeset.ops or changeset.ask or changeset.missing or problems)


def _answer_only(store: Store, changeset_id: str) -> bool:
    """Whether an answered question changed nothing: its only applied op is the answer. Reading it is enough, so nothing
    waits for a look (design 6.25)."""
    cs = store.read().get("changeset", changeset_id)
    applied = [o for o in (cs.data["ops"] if cs is not None else []) if o.get("status") in ("applied", "held")]
    return bool(applied) and all((o.get("op") or {}).get("op") == "answer" for o in applied)


def close_nothing_to_do(store: Store, changeset_id: str) -> None:
    """Close a read that recorded nothing and asked nothing: there is nothing to show, so it is not new."""
    with store.transaction() as tx:
        cs = tx.get("changeset", changeset_id)
        tx.update("changeset", changeset_id, {"reviewed": True, "reviewed_by": "app"}, _ENGINE, read_version=cs.version)
        req = tx.get("request", cs.data["request"])
        tx.update("request", req.id, {"state": "done", "waiting": None}, _ENGINE, read_version=req.version)


def looks_good(store: Store, changeset_id: str, outcome: str | None = None) -> None:
    """Mark a changeset reviewed by the person and its request done. `outcome` is how `changeset.reviewed` tells it
    (`dismissed` for a batch let go); left out, it follows what the changeset holds."""
    with store.transaction() as tx:
        cs = tx.get("changeset", changeset_id)
        if outcome is not None:
            tx.review_outcomes[changeset_id] = outcome
        tx.update("changeset", changeset_id, {"reviewed": True, "reviewed_by": "person"}, _PM, read_version=cs.version)
        req = tx.get("request", cs.data["request"])
        if req is not None:
            tx.update("request", req.id, {"state": "done", "waiting": None}, _PM, read_version=req.version)


def signal(
    store: Store,
    kind: str,
    refs: list[str],
    note: str | None = None,
    now: datetime | None = None,
    *,
    changeset: str | None = None,
    run: str | None = None,
    person: str | None = None,
    learned: list[str] | None = None,
    corrected: list[str] | None = None,
    pasted: bool = False,
    request: str | None = None,
) -> str:
    """Record a correction. `changeset` is the changeset it corrects, and `run` the AI run whose work that was; given
    a changeset, the run is the one that produced it. Both stay empty for a correction of something no run made.
    `person` is who it is counted for, for a kind that is counted for each person. `learned` names the knowledge the
    correction already made (so no learning run is queued for it). `pasted`: the note holds words they pasted.
    `request` is the request that works on what the correction asks for."""
    with store.transaction() as tx:
        return signal_in(
            tx,
            store.plugins.cfg,
            kind,
            refs,
            note,
            now,
            changeset=changeset,
            run=run,
            person=person,
            learned=learned,
            corrected=corrected,
            pasted=pasted,
            request=request,
        )


def signal_in(
    tx: Tx,
    cfg: Any,
    kind: str,
    refs: list[str],
    note: str | None = None,
    now: datetime | None = None,
    *,
    changeset: str | None = None,
    run: str | None = None,
    person: str | None = None,
    learned: list[str] | None = None,
    corrected: list[str] | None = None,
    from_entry: int | None = None,
    pasted: bool = False,
    request: str | None = None,
) -> str:
    """`signal` inside a transaction the caller already holds, so a correction and the change that goes with it are
    written together or not at all. `from_entry` is where the ledger stood before that change (`tx.ledger_position()`
    as the transaction's first step); its Undo then takes both back (`engine.reversal`)."""
    now = now or datetime.now(UTC)
    if changeset is not None and run is None:
        made = tx.get("changeset", changeset)
        run = made.data.get("run") if made is not None else None
    data = {"kind": kind, "refs": refs, "changeset": changeset, "run": run, "note": note, "at": now.isoformat()}
    if pasted:
        data["pasted"] = True
    if request is not None:
        data["request"] = request
    if person is not None:
        data["person"] = person
    if learned:
        data["learned"] = learned
    if corrected:
        data["corrected"] = corrected
    if from_entry is not None:
        data["from_entry"] = from_entry
    record_named(tx, run, refs)  # a correction that names a rule counts it as applied on the run it corrects
    return learn.record(tx, cfg, data, _PM, now)  # and each one that teaches queues its learning


def undo_changeset(store: Store, changeset_id: str, indices: list[int] | None = None, *, settings_back: bool = False):
    """Undo a change and what it taught. `settings_back` says the settings a step of it wrote are already as they were
    (`engine.area_readers.take_back`)."""
    with store.transaction() as tx:
        report, after = undo_changeset_in(store, tx, changeset_id, indices, settings_back=settings_back)
    after()
    return report


def undo_changeset_in(
    store: Store, tx: Tx, changeset_id: str, indices: list[int] | None = None, *, settings_back: bool = False
):
    """`undo_changeset` inside a transaction the caller holds: what the change did is undone, the correction recorded
    and what it taught taken back, together. Returns the report and what is left to do once the transaction ended."""
    report, after = undo_in(store, tx, changeset_id, indices, settings_back=settings_back)
    corrected = _written_by_assistant(tx, changeset_id, report.restored)
    if corrected:
        outcomes = tx.get("changeset", changeset_id).data["ops"]
        undone = [str(r["id"]) for o in outcomes if o["index"] in corrected for r in o.get("records") or []]
        note = f"ops {corrected}"
        signal_in(tx, store.plugins.cfg, "undone", [changeset_id], note, changeset=changeset_id, corrected=undone)
    if indices is None:
        # A correction taken back whole takes back what was learned from it, so the assistant stops following a lesson
        # the person undid.
        taught = {
            entry for sig in tx.find("signal", {"changeset": changeset_id}) for entry in sig.data.get("learned") or []
        }
        undid = WriteContext(actor="pm", trust="trusted", op="undo.learned", changeset=changeset_id)
        reversal.drop_taught_in(tx, taught, undid)
    return report, after


def _written_by_assistant(view: Any, changeset_id: str, indices: list[int]) -> list[int]:
    """The ops among `indices` whose changes were made by the assistant or a plugin (an op with no changes counts as
    the assistant's). An op the person released or ran themselves is their own decision, so undoing it is not a
    correction of the assistant's work. Reads only this change's own ledger entries, once, so an Undo's answer never
    waits on a read of the whole ledger."""
    actors: dict[str, set[str]] = {}
    for entry in view.changes_of(changeset_id):
        actors.setdefault(entry["op"].rpartition("#")[2], set()).add(entry["actor"])
    return [i for i in indices if not actors.get(str(i)) or bool(actors[str(i)] & {"assistant", "plugin"})]


def _item_title(outcome: dict[str, Any]) -> str:
    """What one item of a change is called: its label, or the words it was made with."""
    op = outcome.get("op") or {}
    return " ".join(str(outcome.get("label") or op.get("text") or op.get("title") or op.get("name") or "").split())


def send_back(
    store: Store,
    changeset_id: str,
    note: str,
    now: datetime | None = None,
    *,
    undo_first: bool = True,
    ops: list[int] | None = None,
    brought: bool = False,
) -> str:
    """Queue the work again with the PM's note, first undoing what the assistant did unless the PM keeps it (then
    the old work counts as looked over, and the new run builds on it). With `ops`, the note is about those items alone:
    only they are undone, the change's other items still wait for a look, and the new request names them beside the
    note (`about_items`): their titles are the assistant's or a stranger's words, never the person's. `brought`: some
    words of this note were pasted, so the whole note counts as brought. Returns the new request id."""
    if not note.strip():
        raise ValueError("Say what the assistant should change.")
    now = now or datetime.now(UTC)
    after = None
    about: list[str] = []
    with store.transaction() as tx:
        cs = tx.get("changeset", changeset_id)
        outcomes = cs.data["ops"]
        if ops:
            about = [t for o in outcomes if o["index"] in ops and (t := _item_title(o))]
            _, after = undo_in(store, tx, changeset_id, ops)
        elif undo_first:
            _, after = undo_in(store, tx, changeset_id)
        else:
            looked = {"reviewed": True, "reviewed_by": "person"}
            tx.update("changeset", changeset_id, looked, _PM, read_version=cs.version)
        made = [
            str(r["id"]) for o in outcomes if ops and o["index"] in ops for r in o.get("records") or [] if r.get("id")
        ]
        cfg = store.plugins.cfg
        signal_in(tx, cfg, "sent_back", [changeset_id], note, now, changeset=changeset_id, corrected=made)
        old = tx.get("request", cs.data["request"])
        # Items of the change that were not sent back still wait for a look, so the change stays in the review.
        left = bool(ops) and any(
            o["status"] in ("applied", "held") and o["index"] not in ops
            for o in tx.get("changeset", changeset_id).data["ops"]
        )
        if not left:
            tx.update("request", old.id, {"state": "done", "waiting": None}, _PM, read_version=old.version)
        items = list(dict.fromkeys([*(old.data.get("about_items") or []), *about]))
        named: dict[str, Any] = {"about_items": items} if items else {}
        named |= {"note_brought": True} if brought else {"typed_since": note.strip()}
        again = redo.again_in(tx, old, f"{redo.SENT_BACK}{note.strip()}", _PM, now, previous=old.id, **named)
    if after is not None:
        after()
    return again
