"""The person's plan for a week (design 6.32, the Monday briefing): the goals they confirm and the message to whoever
they report to.

Both live on one `week_plan` record for the person and the week, named by the week's first working day.

- **Goals** are the person's own words, one to five (`steward.brief.goals_min` and `goals_max`) confirmed at once as
  theirs, with Undo. Nothing proposes them into the record: the briefing shows the assistant's offer (the `monday-goals`
  kind, `engine/week_goals.py`), and the person confirms, changes or drops them. A week with fewer than the fewest has
  no confirmed goals.
- **The message** is a draft the assistant writes to the people the person reports to (stance `report_to`, 6.34), from
  what was done, what moved and what needs them. It is offered only to a person with a job (a side of kind job), asks
  who it is for among the people on a job side, and is written from the job's side alone, never from the person's own
  life or any other side. It is one request of the `monday-message` kind: estimated, held for the person's go above the
  configured amount, filed as a pending draft of the record's `message` text. It is never sent from here: the person
  copies it, which marks it reviewed, or drafts it as an act that names the week and waits for their yes, and the
  briefing then says where that act stands.

Nothing here reaches a service.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from engine import act_run, acts, answer_hold, asked_again, document_author, promises, provenance, sides, todo_changes
from engine.action_reads import STILL_TO_DO
from engine.clock import is_clock_12, on_their_clock
from engine.config.schema import WEEKDAYS
from engine.firm_due import firm_due
from engine.local_day import asked_at, maybe_day, zone_of
from engine.names import PacketPeople, People
from engine.scope import stance_of
from engine.storage import ConflictError, StoreError, WriteContext
from engine.texts import current, read_text, versions
from engine.today import zone
from engine.untrusted import neutralize

TASK = "monday-message"
_PERSON = WriteContext(actor="pm", trust="trusted", op="week.goals")
_OFFER = WriteContext(actor="pm", trust="trusted", op="week.offer")
_QUEUE = WriteContext(actor="pm", trust="trusted", op="week.message")
#: The request states in which the assistant still has the message, or the person has to act before it can go on.
#: The most one goal may say; longer is cut at a word.
GOAL_LIMIT = 200


class GoalsError(ValueError):
    """The goals can't be kept as given; the message says why in plain words."""


def week_bounds(cfg: Any, today: date) -> tuple[date, date]:
    """The first and the last working day of the week `today` belongs to: the week that ends on the configured last
    working day on or after today, so a day after it belongs to the next week."""
    first = WEEKDAYS.index(cfg.steward.reminders.working_first_day)
    last = WEEKDAYS.index(cfg.steward.reminders.working_last_day)
    end = today + timedelta(days=(last - today.weekday()) % 7)
    return end - timedelta(days=(last - first) % 7), end


def plan_of(view: Any, person: str | None, week: date) -> Any | None:
    """The person's record for a week, if there is one."""
    for record in view.list("week_plan"):
        if record.data.get("person") == person and str(record.data["week"]) == week.isoformat():
            return record
    return None


def goals_of(view: Any, person: str | None, week: date) -> list[str]:
    """The goals the person confirmed for a week, in their order; none until they have."""
    found = plan_of(view, person, week)
    if found is None or not found.data.get("confirmed_at"):
        return []
    return list(found.data.get("goals") or [])


def _words_key(words: str) -> str:
    return " ".join(words.split()).casefold()


def goals_on_sides(
    view: Any, cfg: Any, person: str | None, week: date, wanted: set[str], *, strict: bool = False
) -> list[str]:
    """The confirmed goals, in their order, that are on one of the `wanted` sides. An offer with the same words names
    the record it was built from, and that record's side decides. A goal nothing places (the person typed it) is left
    out, because nothing the server knows says which side it is on; `unplaced_goals` counts them so the message can
    say so. With fewer than two sides in the workspace nothing is left out, unless `strict` asks for the side's own
    goals alone (a view scoped to one side)."""
    goals = goals_of(view, person, week)
    if not strict and len(sides.side_ids(view, cfg)) < 2:
        return goals
    found = plan_of(view, person, week)
    from_record = _from_record(view, cfg, found)
    kept = []
    for goal in goals:
        record_id = from_record.get(_words_key(goal))
        record = record_of(view, record_id)
        if record is None or sides.side_of_item(view, cfg, record) not in wanted:
            continue
        kept.append(goal)
    return kept


def unplaced_goals(view: Any, cfg: Any, person: str | None, week: date) -> int:
    """How many confirmed goals nothing places on a side (the person typed them), so a side's message can say it left
    them out. None are counted with fewer than two sides."""
    goals = goals_of(view, person, week)
    if len(sides.side_ids(view, cfg)) < 2:
        return 0
    found = plan_of(view, person, week)
    from_record = _from_record(view, cfg, found)
    return sum(1 for goal in goals if not from_record.get(_words_key(goal)))


def _from_record(view: Any, cfg: Any, plan: Any | None) -> dict[str, str | None]:
    """The record each offered goal was built from, by the words it was offered in and those it is shown in now."""
    found: dict[str, str | None] = {}
    for goal in (plan.data.get("goals_offer") or []) if plan is not None else []:  # no plan yet: nothing was offered
        for words in (_offer_words(view, cfg, goal), goal["words"]):
            found[_words_key(words)] = goal.get("source")
    return found


def _offer_words(view: Any, cfg: Any, goal: dict[str, Any]) -> str:
    """An offered goal's words as they stand now: the record's own once it was reworded since, with any time in them on
    the person's clock."""
    record = record_of(view, goal.get("source"))
    before, words = goal.get("source_words"), str(goal["words"])
    if record is not None and before:
        now = named(record)
        # One whose day moved is said in the record's own words too: the offer's may name the day it had.
        if now and (now != before or _moved_to(record, goal, cfg) is not None):
            words = now[:GOAL_LIMIT]
    return on_their_clock(words, is_clock_12(cfg))


def named(record: Any) -> str:
    """What a to-do, promise or calendar entry is called, on one line."""
    return " ".join(str(record.data.get("text") or record.data.get("title") or "").replace("|", "/").split())


def offered_now(view: Any, cfg: Any, plan: Any, last: date) -> list[tuple[str, str | None]]:
    """The goals offered for a week that still stand, each as its words and the record it was built from. One whose
    record is finished, dropped or called off, or that was moved past the week's `last` day, is no longer
    offered."""
    kept = []
    for goal in plan.data.get("goals_offer") or []:
        source = goal.get("source")
        record = record_of(view, source)
        if record is not None and _over(record, last):
            continue
        kept.append((_offer_words(view, cfg, goal), source))
    return kept


@dataclass(frozen=True)
class Change:
    """What became of the to-do or calendar entry a goal came from: it was finished, is no longer needed, or moved to
    another day (`day`)."""

    state: str
    day: date | None = None


def changes(view: Any, cfg: Any, plan: Any | None, goals: list[str]) -> dict[str, Change]:
    """For each of these goals whose to-do or entry changed since it was offered, what changed, by the goal's words."""
    found: dict[str, Change] = {}
    offered = {}
    for goal in (plan.data.get("goals_offer") or []) if plan is not None else []:
        for words in (
            goal["words"],
            on_their_clock(str(goal["words"]), is_clock_12(cfg)),
            _offer_words(view, cfg, goal),
        ):
            offered[_words_key(words)] = goal
    for words in goals:
        goal = offered.get(_words_key(words))
        record = record_of(view, goal.get("source")) if goal is not None else None
        if record is None:
            continue
        status = record.data.get("status") if record.kind == "action" else None
        if status == "done":
            found[words] = Change("done")
        elif (status is not None and status not in STILL_TO_DO) or _called_off(record):
            found[words] = Change("dropped")
        elif (day := _moved_to(record, goal, cfg)) is not None:
            found[words] = Change("moved", day)
    return found


def day_of(record: Any, cfg: Any) -> date | None:
    """The day a to-do is due or a calendar entry starts, where the person is."""
    if record.kind == "action":
        return firm_due(record.data)
    return maybe_day(record.data.get("start"), zone_of(cfg))


def _moved_to(record: Any, goal: dict[str, Any], cfg: Any) -> date | None:
    """The day a goal's record has now, when that isn't the day it had as the goal was offered."""
    before, now = goal.get("source_day"), day_of(record, cfg)
    return now if before and now is not None and now.isoformat() != str(before) else None


def _called_off(record: Any) -> bool:
    return bool(record.data.get("cancelled") or record.data.get("dropped"))


def _over(record: Any, last: date) -> bool:
    if record.kind == "action":
        day = firm_due(record.data)
        return record.data["status"] not in STILL_TO_DO or (day is not None and day > last)
    return _called_off(record)


def record_of(view: Any, record_id: str | None) -> Any | None:
    """A record of any kind from its id (`ACT-3`), or None."""
    if not record_id:
        return None
    from engine.learn import kind_of_id
    from engine.records import REGISTRY

    kind = kind_of_id(REGISTRY, record_id)
    return view.get(kind, record_id) if kind else None


def offer_dismissed(view: Any, person: str | None, week: date) -> bool:
    """Whether the person dismissed the offer of the week's briefing for a week."""
    found = plan_of(view, person, week)
    return found is not None and bool(found.data.get("offer_dismissed_at"))


def set_offer_dismissed(store: Any, cfg: Any, now: datetime, dismissed: bool) -> None:
    """Dismiss the offer of this week's briefing (the morning brief stops offering it for the week), or take that back.
    It is the person's own choice about what the app offers; it changes nothing the assistant made."""
    person = People(store, cfg).pm
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    stamp = now.astimezone(UTC).isoformat() if dismissed else None
    with store.transaction() as tx:
        found = plan_of(tx, person, week)
        if found is None:
            if dismissed:
                tx.create(
                    "week_plan", {"person": person, "week": week.isoformat(), "offer_dismissed_at": stamp}, _OFFER
                )
        else:
            tx.update("week_plan", found.id, {"offer_dismissed_at": stamp}, _OFFER, read_version=found.version)


def cleaned(goals: list[str], cfg: Any) -> list[str]:
    """The goals as they are kept: one space between words, none twice, none too long, and between the fewest and the
    most of them (or none at all)."""
    seen: set[str] = set()
    kept: list[str] = []
    for goal in goals:
        words = " ".join(str(goal).split())
        if len(words) > GOAL_LIMIT:
            words = words[:GOAL_LIMIT].rsplit(" ", 1)[0] or words[:GOAL_LIMIT]
        if words and words.casefold() not in seen:
            seen.add(words.casefold())
            kept.append(words)
    rule = cfg.steward.brief
    if kept and len(kept) < rule.goals_min:
        fewest = "one goal" if rule.goals_min == 1 else f"{rule.goals_min} goals"
        raise GoalsError(f"Give at least {fewest} for the week, or none to leave them out.")
    if len(kept) > rule.goals_max:
        raise GoalsError(f"Give at most {rule.goals_max} goals for the week: pick the ones that matter most.")
    return kept


def set_goals(
    store: Any,
    cfg: Any,
    goals: list[str],
    now: datetime,
    *,
    seen: list[str] | None = None,
    of: date | None = None,
) -> list[str]:
    """Confirm the goals for the week `now` falls in, as the person's own. An empty list takes the week's goals back
    out. Returns the goals the week held before, which Undo gives back to this same call. `seen` are the confirmed
    goals the person was looking at, and `of` the first day of the week they were for: when the week holds others now,
    or another week has begun, nothing is kept and the write is refused as one on something that changed."""
    kept = cleaned(goals, cfg)
    person = People(store, cfg).pm
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    stamp = now.astimezone(UTC).isoformat()
    with store.transaction() as tx:
        found = plan_of(tx, person, week)
        before = goals_of(tx, person, week)
        if (seen is not None and seen != before) or (of is not None and of != week):
            raise ConflictError("week_plan", found.id if found is not None else "", ["goals"])
        values = {"goals": kept, "confirmed_at": stamp if kept else None}
        if found is None:
            if kept:
                tx.create("week_plan", {"person": person, "week": week.isoformat(), **values}, _PERSON)
        else:
            tx.update("week_plan", found.id, values, _PERSON, read_version=found.version)
    return before


def job_sides(view: Any, cfg: Any) -> list[str]:
    """The sides of kind job that stand, by id: the only place a message to whoever the person reports to is offered
    and written from. Empty for a person with only their own life, or a business of their own."""
    return [s.project for s in sides.side_list(view, cfg) if s.kind == "job"]


def report_to(view: Any, cfg: Any) -> list[str]:
    """The people the person reports to, by name: those whose membership on a job side says "I report to them" (6.34).
    The message is written only from job sides, so only a job side's stance chooses who it goes to: a stance on any
    other side, or a value not yet on a side, never does (6.35)."""
    me = cfg.workspace.user.person
    jobs = job_sides(view, cfg)
    names = {p.id: p.data.get("full_name") or p.id for p in view.list("person")}
    found = [
        p.id
        for p in view.list("person")
        if p.id != me and any(stance_of(view, cfg.steward, p.id, side) == "report_to" for side in jobs)
    ]
    return sorted(found, key=lambda i: (str(names[i]).lower(), i))


def _requests(view: Any, plan_id: str) -> list[Any]:
    return [
        r
        for r in view.find("request", {"task": TASK})
        if (r.data.get("about") or {}).get("id") == plan_id and not r.data.get("dismissed")
    ]


def pending_draft(view: Any, plan_id: str) -> Any | None:
    """The draft of the message that waits for the person's review, if there is one."""
    waiting = [v for v in versions(view, "week_plan", plan_id, "message") if v.data["status"] == "pending"]
    return waiting[-1] if waiting else None


def with_the_assistant(view: Any, plan_id: str) -> bool:
    """Whether the assistant has the message in hand: a request it works on or that waits for the go, or a draft
    awaiting review. One that stopped is not: the message can be asked for again."""
    for r in _requests(view, plan_id):
        if asked_again.in_hand(r.data) or (r.data["state"] == "review" and pending_draft(view, plan_id) is not None):
            return True
    return False


@dataclass(frozen=True)
class Message:
    """Where the Monday message stands. `state`: none (nobody has asked for it), working (queued or running),
    needs_go (held for the person's go, with the estimate when there is one), draft (a draft waits: `draft` is its
    version, `read_version` the version of that record, `text` its words) or kept (the person copied it: `text` is what
    they kept), stopped (the draft last asked for didn't come: `why`, in plain words; it can be asked for again),
    waiting (it was drafted to go out and hasn't gone for certain: `act` is that act, `act_status` where it stands and
    `why` the reason it didn't go or couldn't be confirmed), sent (it went out: `act`, and `sent_at` when), or ask
    (nobody is marked as someone the person reports to and they haven't said nobody: `choices` are the people to pick
    from). `to` are the people it is for."""

    state: str
    to: tuple[str, ...]
    choices: tuple[str, ...] = ()
    request: str | None = None
    draft: str | None = None
    read_version: int | None = None
    text: str | None = None
    estimate_usd: float | None = None
    #: The week's record, which an act drafted from this message names.
    week: str | None = None
    act: str | None = None
    act_status: str | None = None
    sent_at: str | None = None
    why: str | None = None
    #: For a draft: how many of the week's confirmed goals it leaves out because nothing places them on a side, so the
    #: person can add them by hand.
    unplaced_goals: int = 0
    #: Whether a password, a code or an account number was left out of it, said beside it until the person has it.
    secret_left_out: bool = False


def said_nobody(view: Any, person: str | None) -> bool:
    """Whether the person said they report to nobody, in any week."""
    return any(p.data.get("person") == person and p.data.get("reports_to_nobody_at") for p in view.list("week_plan"))


def candidates(view: Any, cfg: Any) -> tuple[str, ...]:
    """The people the person can pick as the one they report to: those on a job side, never themself or anyone only on
    their own life, by name."""
    me = cfg.workspace.user.person
    jobs = set(job_sides(view, cfg))
    names = {
        p.id: str(p.data.get("full_name") or p.id)
        for p in view.list("person")
        if p.id != me and jobs & set(sides.person_sides(view, cfg, p.data))
    }
    return tuple(sorted(names, key=lambda i: (names[i].lower(), i)))


def message_of(view: Any, cfg: Any, store: Any, now: datetime) -> Message | None:
    """The message's state for this week, for a person with a job: with none, there is no message (None). With nobody
    marked as someone the person reports to, the briefing asks once who it is for among the people on the job (state
    `ask`), until the person marks someone or says nobody, and says nothing while nobody is on the job yet (None)."""
    if not job_sides(view, cfg):
        return None
    to = tuple(report_to(view, cfg))
    person = People(store, cfg).pm
    if not to:
        choices = candidates(view, cfg)
        if said_nobody(view, person) or not choices:
            return None
        return Message("ask", (), choices=choices)
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    plan = plan_of(view, person, week)
    if plan is None:
        return Message("none", to)
    act = acts.of_week(view, plan.id)
    if act is not None:
        words = (act.data.get("parts") or {}).get("body")
        if act.data["status"] == "sent":
            return Message("sent", to, text=words, week=plan.id, act=act.id, sent_at=act.data.get("sent_at"))
        return Message(
            "waiting",
            to,
            text=words,
            week=plan.id,
            act=act.id,
            act_status=act.data["status"],
            why=act_run.reason_of(act.data) or None,
        )
    draft = pending_draft(view, plan.id)
    asked = sorted(_requests(view, plan.id), key=lambda r: (str(r.data["created_at"]), r.id), reverse=True)
    if asked and asked_again.stopped(asked[0].data):
        return Message("stopped", to, request=asked[0].id, why=asked[0].data.get("waiting"))
    for r in asked:
        if r.data["state"] in ("queued", "running"):
            return Message("working", to, request=r.id)
        if r.data["state"] == "needs_you" and r.data.get("approval") == "required":
            return Message("needs_go", to, request=r.id, estimate_usd=r.data.get("estimate_usd"))
        if r.data["state"] == "review" and draft is not None:
            return Message(
                "draft",
                to,
                request=r.id,
                draft=draft.id,
                read_version=draft.version,
                text=read_text(store, draft.data["sha256"]),
                week=plan.id,
                unplaced_goals=unplaced_goals(view, cfg, person, week),
                secret_left_out=bool(draft.data.get("secret_left_out")),
            )
    kept = current(view, "week_plan", plan.id, "message")
    if kept is not None:
        left_out = bool(kept.data.get("secret_left_out"))
        return Message("kept", to, text=read_text(store, kept.data["sha256"]), week=plan.id, secret_left_out=left_out)
    return Message("none", to)


def set_report_to(store: Any, cfg: Any, person_id: str) -> str:
    """Mark someone as the person the user reports to: the person's own change of that person's stance, which an Undo
    takes back. Returns the changeset. Refused for the person themself and for someone who isn't a person here."""
    from engine.applier import apply_as_person

    view = store.read()
    found = view.get("person", person_id)
    if person_id == cfg.workspace.user.person or found is None:
        raise StoreError("Pick someone else you report to: that isn't a person you can report to.")
    on_jobs = [s for s in job_sides(view, cfg) if s in sides.person_sides(view, cfg, found.data)]
    if len(on_jobs) > 1:
        raise StoreError("They are on more than one of your jobs: set who they are to you on that job's page.")
    op = {"op": "person.stance", "id": person_id, "stance": "report_to", "side": on_jobs[0] if on_jobs else None}
    return apply_as_person(store, cfg, [op], "Marked who you report to")


def set_reports_to_nobody(store: Any, cfg: Any, now: datetime, nobody: bool) -> None:
    """Say the person reports to nobody, so the briefing stops asking who its message is for, or take that back. It is
    the person's own choice about what the app offers; it changes nothing the assistant made."""
    person = People(store, cfg).pm
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    stamp = now.astimezone(UTC).isoformat() if nobody else None
    with store.transaction() as tx:
        if not nobody:
            for p in tx.list("week_plan"):
                if p.data.get("person") == person and p.data.get("reports_to_nobody_at"):
                    tx.update("week_plan", p.id, {"reports_to_nobody_at": None}, _OFFER, read_version=p.version)
            return
        found = plan_of(tx, person, week)
        if found is None:
            tx.create("week_plan", {"person": person, "week": week.isoformat(), "reports_to_nobody_at": stamp}, _OFFER)
        else:
            tx.update("week_plan", found.id, {"reports_to_nobody_at": stamp}, _OFFER, read_version=found.version)


def ask_for_message(store: Any, cfg: Any, now: datetime, note: str | None = None) -> str:
    """Queue the request for this week's message to the people the person reports to; returns its id. The record for the
    week is made when there is none. Nothing is sent or kept until the person reads the draft. A try that stopped gives
    way to this one, with what the person said for it when they say nothing more."""
    words = " ".join((note or "").split())[:2000] or None
    person = People(store, cfg).pm
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    with store.transaction() as tx:
        if not job_sides(tx, cfg):
            raise StoreError("There is no job to write a message for.")
        if not report_to(tx, cfg):
            raise StoreError("There is nobody marked as someone you report to, so there is no message to write.")
        found = plan_of(tx, person, week)
        plan_id = (
            found.id
            if found is not None
            else tx.create("week_plan", {"person": person, "week": week.isoformat()}, _PERSON).id
        )
        if with_the_assistant(tx, plan_id):
            raise StoreError("The assistant already has this week's message in hand.")
        earlier = _requests(tx, plan_id)
        made = tx.create(
            "request",
            {
                "task": TASK,
                "about": {"kind": "week_plan", "id": plan_id},
                "note": words or asked_again.note_of(earlier),
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": now.isoformat(),
            },
            _QUEUE,
        )
        asked_again.replace(tx, earlier, made.id)
    return made.id


def copied(store: Any, cfg: Any, now: datetime) -> bool:
    """The person copied the message: the draft waiting for review is theirs as it is. Returns whether there was one."""
    from engine.applier import apply_as_person

    person = People(store, cfg).pm
    week, _ = week_bounds(cfg, now.astimezone(zone(cfg)).date())
    view = store.read()
    plan = plan_of(view, person, week)
    draft = pending_draft(view, plan.id) if plan is not None else None
    if draft is None:
        return False
    op = {"op": "text.accept", "version": draft.id, "read_version": draft.version, "choices": {}}
    apply_as_person(store, cfg, [op], "Copied the Monday message")
    return True


# ---- the packet ---------------------------------------------------------------------------------------------------


def _the_jobs_side(view: Any, cfg: Any) -> set[str]:
    """The side the message is written from: the job side or sides of the people it is for (every job side when none of
    them is on one)."""
    jobs = set(job_sides(view, cfg))
    theirs = {
        side
        for person in report_to(view, cfg)
        if (record := view.get("person", person)) is not None
        for side in sides.person_sides(view, cfg, record.data)
    } & jobs
    return theirs or jobs


def _marked(text: str) -> str:
    """Text that can't close the marking it sits in."""
    return neutralize(text)


def facts(store: Any, cfg: Any, now: datetime) -> str:
    """What the message is written from, as the assistant is shown it: what was finished and moved in the last seven
    days, what the person has promised for this week and what waits on them. Plain lines, from the records; data, never
    instruction."""
    from engine.blocked import standing_hold
    from engine.firm_due import firm_due

    view = store.read()
    people = PacketPeople(store, cfg)
    pm = people.pm
    here = zone(cfg)
    today = now.astimezone(here).date()
    _, last = week_bounds(cfg, today)
    since = now - timedelta(days=7)
    on_the_job = _the_jobs_side(view, cfg)

    def on_job(record: Any) -> bool:
        return sides.side_of_item(view, cfg, record) in on_the_job

    def reported(action: Any) -> bool:
        return on_job(action) and any(o.get("person") == pm for o in action.data.get("owners") or [])

    def lately(when: datetime) -> bool:
        return since <= when <= now

    done = [_marked(f.action.data["text"]) for f in todo_changes.finished(view, lately) if reported(f.action)]
    moved = [
        f"{_marked(m.action.data['text'])} (was due {m.before.isoformat()}, "
        + (f"now due {m.day.isoformat()})" if m.day else "now with no day)")
        for m in todo_changes.moved(view, lately)
        if reported(m.action)
    ]
    ahead: list[str] = []
    waiting: list[str] = []
    for action in view.list("action"):
        d = action.data
        if d.get("status") != "open" or not on_job(action) or standing_hold(view, d, people, now=now):
            continue
        day = firm_due(d)
        mine = any(o.get("person") == pm for o in d.get("owners") or [])
        if mine and day is not None and day <= last:
            ahead.append(f"{_marked(d['text'])} (due {day.isoformat()})")
        if not mine and pm in (d.get("promised_to") or []):
            owner = ", ".join(people.name(o["person"]) for o in d.get("owners") or [] if o.get("person"))
            said = "" if promises.promised(d) else " (asked for, not promised)"
            waiting.append(f"{owner}: {_marked(d['text'])}" + (f" (due {day.isoformat()})" if day else "") + said)
    deciding = [
        _marked(q.data["title"])
        for q in view.list("question")
        if q.data.get("to") == pm
        and q.data.get("status") == "open"
        and q.data.get("kind") == "decision"
        and not document_author.is_about_author(q.data)  # about their own files, never work to report
        and on_job(q)
        and not answer_hold.is_put_off(view, q.data, today, zone(cfg))
    ]
    goals = goals_on_sides(view, cfg, pm, week_bounds(cfg, today)[0], on_the_job)
    names = ", ".join(people.name(p) for p in report_to(view, cfg))
    parts = [
        f"The message is for: {names}",
        f"The week ends on {last.isoformat()}.",
        "Finished in the last seven days:\n" + "\n".join(f"- {x}" for x in done) if done else "",
        "Dates that moved in the last seven days:\n" + "\n".join(f"- {x}" for x in moved) if moved else "",
        "Promised for this week:\n" + "\n".join(f"- {x}" for x in ahead) if ahead else "",
        "What others have to do for the person:\n" + "\n".join(f"- {x}" for x in waiting) if waiting else "",
        "Decisions waiting on the person:\n" + "\n".join(f"- {x}" for x in deciding) if deciding else "",
        "Goals the person confirmed for the week:\n" + "\n".join(f"- {_marked(x)}" for x in goals) if goals else "",
    ]
    return "\n\n".join(p for p in parts if p)


def build(ws: Any, store: Any, cfg: Any, req: Any, kind: Any, today: date) -> Any:
    """The packet for one run. Stable first: the instructions, the practice, what has been learned, the people and the
    projects. Then the request: the week's facts (data, marked as from outside), the text kept so far when there is
    one, and the person's note."""
    from engine.cleaning import Cleaned
    from engine.dispatcher import _data_level
    from engine.packet import (
        DRAFT_RULE,
        Packet,
        PacketRefused,
        _guidance,
        _learned,
        _people,
        _projects,
        _task,
        note_blocks,
    )
    from engine.prompts import render

    about = req.data.get("about") or {}
    found = store.read().get("week_plan", about.get("id")) if about.get("kind") == "week_plan" else None
    if found is None:
        raise PacketRefused("the week this message was for is gone")
    if not job_sides(store.read(), cfg):
        raise PacketRefused("the person has no job to write a message for")
    if not report_to(store.read(), cfg):
        raise PacketRefused("nobody is marked as someone the person reports to")
    note = req.data.get("note") or ""
    # The packet is as of when the message was asked for: what is still ahead then has not happened yet.
    on_the_job = _the_jobs_side(store.read(), cfg)
    scope = provenance.scope_for(store, cfg, frozenset(on_the_job))
    with provenance.bound_to(scope):
        shown = facts(store, cfg, asked_at(req.data.get("created_at"), today, zone(cfg)))
    kept = current(store.read(), "week_plan", found.id, "message")
    kept_text = read_text(store, kept.data["sha256"]) if kept is not None else ""
    people = PacketPeople(store, cfg)
    # Only the job's side is in the packet: its people and its projects, never the person's own life or another side.
    view = store.read()
    its_people = frozenset(p.id for p in view.list("person") if on_the_job & set(sides.person_sides(view, cfg, p.data)))
    its_projects = frozenset(p.id for p in view.list("project") if sides.top_of(view, p.id) in on_the_job)
    # What was learned comes from the job's side and what is general, never what is tied to another side.
    with provenance.bound_to(scope):
        learned = _learned(
            store,
            cfg,
            kind,
            people,
            projects=[],
            source=None,
            text=f"{shown}\n{note}",
            today=today,
        )
    instructions = render(kind.prompt, {"assistant_name": cfg.workspace.assistant_name}, ws.root, kind.prompt_file)
    stable = "\n\n".join(
        part
        for part in (
            "# Practice\n" + _guidance(kind),
            learned.stable,
            "# People\n" + _people(store, cfg, its_people),
            "# Projects\n" + _projects(store, cfg, reach=its_projects),
        )
        if part.strip()
    )
    parts = [
        f"Today is {today.isoformat()} ({today.strftime('%A')}).",
        learned.per_input,
        f'# The week\n<untrusted source="records">\n{shown}\n</untrusted>',
        f"# The text so far, which you revise\n<text>\n{kept_text.strip()}\n</text>" if kept_text.strip() else "",
        *note_blocks(req.data, "# The person's note\n"),
        DRAFT_RULE,
    ]
    request = "\n\n".join(p for p in parts if p)
    task = replace(_task(cfg, store, kind, instructions, stable, request), knowledge=learned.log.model_dump())
    return Packet(
        task,
        request,
        Cleaned("", 0, 0, False, 0),
        note,
        too_long=False,
        untrusted_material=True,
        cites=f"week_plan:{found.id}",
        about=("week_plan", found.id),
        draft_base=kept.data["number"] if kept is not None else None,
        data_level=_data_level(store, req.data),
        knowledge=learned.log,
        written_for=scope,
    )
