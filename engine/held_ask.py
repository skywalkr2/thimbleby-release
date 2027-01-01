"""A held item as a question (design 7.6, 7.7): what the person is asked to confirm, in structured form so the screen
words it as "Close 'X'?" with a button that names the result. The holds that rest on an inference, that name a day the
rules found, that end or move a promise, or that would drop something that already reached someone, are shaped here;
every other step that can wait is shaped by `engine.held_steps`, so nothing that waits is ever shown as only a change
to look at. `of_outcome` is how a screen asks for a held step's question. Reads only."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from engine import held_steps
from engine.local_day import day_text, zone_of

CLOSE, DATE, OWNER, ROUTING, DROP, MOVE, PART = "close", "date", "owner", "routing", "drop", "move", "part"
#: A guess at how long a to-do takes, held for the person to keep.
EFFORT = "effort"
#: A reminder proposed for a dated fact or a to-do, held for the person to keep.
REMIND = "remind"
#: An ending whose words say only "closed": the person is asked whether it is done by its owners or no longer needed.
ENDING = "ending"
#: A rule the person stated that contradicts one in force: which wins is the person's to say.
CONTRADICTION = "contradiction"
#: A rule written beside outside words that isn't just the whole of what the person typed: save it, change it, or not.
TYPED_RULE = "typed_rule"
#: A day the rules found in the words of a message: the person is asked whether it is the right day.
FACT_DATE = "fact_date"
#: An organization the evidence doesn't settle: is it one already kept, and which, or another one.
ORGANIZATION = "organization"
#: A suggested project that could be on more than one side: which one it goes on is the yes.
PROJECT_SIDE = "project_side"
#: A way to reach a saved person that an input gives: the person is asked to add it.
CONTACT = "contact"
#: A relation to the person that an input gives for someone saved: the person is asked to save it.
RELATION = "relation"
#: A sender's address for someone saved with only a name: the person is asked whether the sender is them.
SENDER = "sender"
#: Someone an input names who isn't on file: the person is asked whether to add them.
PERSON = "person"


def _text(record: Any) -> str:
    data = record.data
    return " ".join(str(data.get("text") or data.get("title") or "").split())


def _told(view: Any, people: Any, record: Any, cfg: Any = None) -> tuple[list[str], str | None]:
    """The people an action or question already reached, and the earliest day they were told. For an action, given the
    config, only the people who are told when it is dropped (`endings.told_people`): never the person themself nor
    anyone they only watch or report to. Which of them a note can reach is `_notes`."""
    data = record.data
    if record.kind == "action":
        told = {
            **(data.get("told") or {}),
            **{p: (days or [None])[0] for p, days in (data.get("followed_up") or {}).items()},
        }
        if cfg is not None:
            from engine.endings import told_people

            told = {p: told[p] for p in told_people(view, cfg, people.pm, record)}
        names = [people.name(p) for p in told]
        days = sorted(str(d) for d in told.values() if d)
        return names, days[0] if days else None
    if data.get("status") == "sent" or data.get("sent_at"):
        return [people.name(data["to"])], (day_text(data["sent_at"], zone_of(cfg)) if data.get("sent_at") else None)
    return [], None


def _notes(view: Any, people: Any, action: Any, cfg: Any) -> dict[str, Any] | None:
    """Who a note goes to when this action is dropped, and who has no address on file (`endings.drop_notes`)."""
    from engine import endings

    found = endings.drop_notes(view, cfg, people, [action]) if cfg is not None else None
    return asdict(found) if found is not None else None


def _ending(people: Any, found: Any, op: dict[str, Any], reporter: str | None) -> dict[str, Any]:
    """What an ending read from an input says happened, for the line that asks the person to keep it: the `record` it is
    about, who owns it (`owners`, as the workspace writes an owner) and who the input says reported it, and for a move
    its new day (`value`) or the words of it (`due_words`) and the day it has now (`from_value`), for a part what was
    delivered and what is left, and for a drop the reason."""
    owners = [people.owner(o, found.data) for o in found.data.get("owners") or []]
    shown: dict[str, Any] = {
        "record": found.id,
        "owners": owners,
        "reporter": people.name(reporter) if reporter else None,
    }
    if op["op"] == "action.move":
        shown |= {
            "value": str(op["due"]) if op.get("due") else None,
            "from_value": str(found.data["due"]) if found.data.get("due") else None,
            "due_words": op.get("due_words"),
        }
        shown["earlier"] = (found.data.get("evidence") or {}).get("quote")
    elif op["op"] == "action.part":
        shown |= {"delivered": op.get("delivered"), "left": op.get("left")}
    elif op["op"] == "action.drop":
        shown["reason"] = op.get("reason")
    return shown


def _told_in(view: Any, op: dict[str, Any], request: str | None) -> dict[str, str | None]:
    """What a day found in a message is said with, so the question isn't a line of an invoice: the message's title,
    who sent it, and the one amount its sentence names."""
    from engine import filing, receipts

    asked = view.get("request", request) if request else None
    source = view.get("source", asked.data["source"]) if asked is not None and asked.data.get("source") else None
    if source is None:
        return {}
    amounts = list(dict.fromkeys(receipts.amounts(str(op.get("text") or ""))))
    return {
        "from_title": " ".join(str(source.data.get("title") or "").split()) or None,
        "from_name": filing.sender_name_of(view, {"source": source.id}),
        "amount": amounts[0] if len(amounts) == 1 and op.get("on_kind") in ("deadline", "bill") else None,
    }


def _about_person(op: dict[str, Any]) -> str | None:
    """The saved person a held contact detail or relation is about, or None for any other op."""
    if op.get("op") == "person.contact":
        return op.get("person") or None
    if op.get("op") == "record.set" and op.get("kind") == "person" and op.get("field") == "relation":
        return op.get("id") or None
    return None


def _side_name(view: Any, cfg: Any, data: dict[str, Any], request: str | None) -> str | None:
    """The name of the side a proposal about a person is for: the side of its input's request that the person is on,
    else the person's only side. None with fewer than two sides or when it can't be told."""
    if cfg is None:
        return None
    from engine import provenance, sides

    held = sides.person_sides(view, cfg, data)
    came = provenance.item_sides(view, cfg, request=request) or frozenset()
    both = [s for s in held if s in came] or (held if len(held) == 1 else [])
    if not both:
        return None
    return sides.side_names(view, cfg).get(both[0]) or None


def project_side(view: Any, cfg: Any, op: dict[str, Any]) -> str | None:
    """The side a project the assistant proposes would go on, by its name: the one the project it would be inside is on.
    Empty when it would be on none of them, and None for a person with fewer than two, who has nothing to tell apart."""
    from engine import sides

    names = sides.side_names(view, cfg)
    if len(names) < 2:
        return None
    return names.get(sides.side_of_project(view, cfg, op.get("parent")) or "", "")


def _org_choices(view: Any, cfg: Any, ids: list[str]) -> list[dict[str, str]]:
    """Each candidate organization: its id, its name and what tells it apart, the name of its side and one mail domain
    of its people, where it has them."""
    from engine import organizations, sides

    names = sides.side_names(view, cfg) if cfg is not None else {}
    found = []
    for org_id in ids:
        org = view.get("organization", org_id)
        if org is None:
            continue
        where = [names[s] for s in sorted(organizations.sides_of(view, cfg, org)) if s in names] if cfg else []
        domains = sorted(organizations.known_domains(view, cfg, org_id)) if cfg is not None else []
        detail = ", ".join([*where[:1], *domains[:1]])
        found.append({"id": org_id, "name": str(org.data["name"]), "detail": detail})
    return found


def describe(
    view: Any,
    people: Any,
    op: dict[str, Any],
    *,
    reporter: str | None = None,
    choice: bool = False,
    cfg: Any = None,
    contradiction: bool = False,
    organization: dict[str, Any] | None = None,
    reason: str | None = None,
    request: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """The held op as a question: `ask` (close, date, owner, routing, drop, move or part, and the others below, else
    `step`, whose `step` names the shape in `engine.held_steps`; a step whose record is gone, or an add-on's own, is
    asked by its `label`), `item` (the words of what it is about), `value` (what it would change to), `from_value`
    (what it is now), `to_name`, `told` (people already reached) and `told_on`, and `quote` (the words the
    assistant rested it on). An ending of an action also says what the input says happened (see `_ending`);
    `reporter` is who said it. With `choice`, a close or a drop of an action is the one question "done by its owners, or
    no longer needed?" (`ask` is `ending`), whatever op the assistant proposed, and it carries `told` and `told_on` like
    a drop. With `cfg`, `drop_notes` says who gets a note and who has no address. With `contradiction`, a rule that
    names the rules it contradicts is the question of which one wins: `item` is the new rule, `against` the words of
    each active rule it contradicts and `record` the first of them. With `organization` (the hold's `asks`), the
    question of whether the named organization is one already kept: `item` is the name and `choices` the candidates,
    each with its `id`, `name` and a `detail` (the side it is on and one mail domain its people have); for a rule
    written beside outside words, `item` is the rule, `typed` what the person typed and `added` and `left_out` the
    difference. A way to reach a saved person (`contact`, its kind in `detail_kind`), a relation (`relation`) or a
    sender's address for someone saved with only a name (`sender`, known by the hold's `reason`) names the person in
    `item`, the value in `value` and the side it is for in `side_name` (the side of the input's `request` the person is
    on). For a new project `side_name` is the side it would go on (`project_side`)."""
    shaped = _shaped(
        view,
        people,
        op,
        reporter=reporter,
        choice=choice,
        cfg=cfg,
        contradiction=contradiction,
        organization=organization,
        reason=reason,
        request=request,
    )
    if shaped is None:
        shaped = {**held_steps.describe(view, people, op, label), "quote": (op.get("evidence") or {}).get("quote")}
        if op.get("op") == "project.add" and cfg is not None:
            shaped["side_name"] = project_side(view, cfg, op)
    about = _RECORDS.get(op.get("op", ""))
    if about and op.get("id") and "record" not in shaped and view.get(about, op["id"]) is not None:
        shaped["record"] = op["id"]
    if shaped.get("record") and "record_kind" not in shaped:
        shaped["record_kind"] = "rule" if shaped["ask"] == CONTRADICTION else about or op.get("kind") or "action"
    return shaped


#: The kind of record the ops shaped here name by their `id`.
_RECORDS = {
    "action.close": "action",
    "action.drop": "action",
    "action.move": "action",
    "action.part": "action",
    "action.owners": "action",
    "question.done": "question",
    "question.drop": "question",
    "question.move": "question",
}


def of_outcome(
    view: Any,
    people: Any,
    outcome: dict[str, Any],
    *,
    cfg: Any,
    request: str | None = None,
    asked_at: str | None = None,
    now: Any = None,
    outcomes: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """The question a held step asks, from its outcome in the change that holds it: the one place every screen's words
    for it come from. It stays until it is answered. `asked_at` is when the change was made. `day_passed` is the day it
    would set or is about, once that day came and went while it waited. `now` is the moment it is shown. With the
    change's `outcomes`, news of a project names what else of it comes in with the same yes (`comes_with`)."""
    from engine import endings, held_lapse, project_news, rule_contradiction

    asked = describe(
        view,
        people,
        outcome.get("op") or {},
        reporter=outcome.get("reporter"),
        choice=any(p.get("check") == endings.CHOICE_CHECK for p in outcome.get("problems") or []),
        cfg=cfg,
        contradiction=rule_contradiction.is_held_for(outcome),
        organization=outcome.get("asks"),
        reason=outcome.get("reason"),
        request=request,
        label=outcome.get("label"),
    )
    if asked["ask"] == TYPED_RULE:
        # Where it applies and what it pauses or checks, which the question says beside the rule's own words.
        back = outcome.get("read_back") or {}
        asked |= {key: back.get(key) for key in ("applies", "pauses", "check")}
    if others := project_news.with_it(outcome, list(outcomes)):
        asked["comes_with"] = [of_outcome(view, people, o, cfg=cfg, request=request) for o in others]
        asked["step"] = "standing" if asked["ask"] == "step" else asked.get("step")
    if (outcome.get("op") or {}).get("op") == "project.add":
        asked["todos"] = _waiting_for_the_project(view, outcomes)
    passed = held_lapse.day_passed(view, cfg, outcome, asked_at, now)
    return {**asked, "day_passed": passed.isoformat() if passed else None}


def _waiting_for_the_project(view: Any, outcomes: Sequence[dict[str, Any]]) -> list[str]:
    """The to-dos the same change made that are on no project: the answer about the new one says where they go."""
    made = [r["id"] for o in outcomes for r in o.get("records") or [] if r.get("kind") == "action"]
    found = [view.get("action", i) for i in dict.fromkeys(made)]
    return [a.id for a in found if a is not None and not a.data.get("project")]


def _shaped(
    view: Any,
    people: Any,
    op: dict[str, Any],
    *,
    reporter: str | None,
    choice: bool,
    cfg: Any,
    contradiction: bool,
    organization: dict[str, Any] | None,
    reason: str | None,
    request: str | None,
) -> dict[str, Any] | None:
    """The question of a hold this module shapes itself, or None for any other step or a record that isn't there."""
    name = op.get("op", "")
    quote = (op.get("evidence") or {}).get("quote")
    if name == "event.add" and op.get("delivery"):
        # News of a parcel that is on the schedule already: what it would change there, never "add it".
        shaped = held_steps.delivery(view, cfg, op, (organization or {}).get("delivery"))
        return {**shaped, "quote": quote} if shaped is not None else None
    if organization and organization.get("candidates"):
        return {
            "ask": ORGANIZATION,
            "item": organization["organization"],
            "choices": _org_choices(view, cfg, organization["candidates"]),
            "quote": quote,
        }
    if organization and organization.get("sides") and name == "project.add":
        # Which side it goes on is all that is asked, and nothing of the message is said with it.
        from engine import sides

        names = sides.side_names(view, cfg)
        found = [{"id": s, "name": names[s], "detail": ""} for s in organization["sides"] if s in names]
        return {"ask": PROJECT_SIDE, "item": str(op.get("name") or ""), "choices": found}
    if organization and organization.get("typed") and name == "rule.add":
        from engine import typed_rule

        return {"ask": TYPED_RULE, **typed_rule.question(op, organization)}
    if contradiction and name == "rule.add":
        from engine.ops import RuleAddOp
        from engine.rule_contradiction import contradicted

        against = contradicted(view, RuleAddOp.model_validate(op))
        if not against:
            return None
        return {
            "ask": CONTRADICTION,
            "item": " ".join(str(op.get("text") or "").split()),
            "against": [" ".join(str(r.data.get("text") or r.data["name"]).split()) for r in against],
            "record": against[0].id,
            "quote": quote,
        }
    if choice and name in ("action.close", "action.drop"):
        found = view.get("action", op.get("id", ""))
        if found is None:
            return None
        told, on = _told(view, people, found, cfg)
        return {
            "ask": ENDING,
            "item": _text(found),
            "told": told,
            "told_on": on,
            "drop_notes": _notes(view, people, found, cfg),
            "quote": quote,
            **_ending(people, found, {"op": "action.close"}, reporter),
        }
    if name == "person.add" and str(op.get("full_name") or "").strip():
        return {
            "ask": PERSON,
            "item": " ".join(str(op["full_name"]).split()),
            "value": " ".join(str(op.get("role") or "").split()) or None,
            "quote": quote,
        }
    about = _about_person(op)
    if about is not None:
        found = view.get("person", about)
        if found is None:
            return None
        from engine import sender_link

        ask = (SENDER if reason == sender_link.WAITS else CONTACT) if name == "person.contact" else RELATION
        return {
            "ask": ask,
            "item": people.name(about),
            "value": " ".join(str(op.get("value") or "").split()),
            "detail_kind": op.get("kind") if name == "person.contact" else None,
            "side_name": _side_name(view, cfg, found.data, request),
            "quote": quote,
        }
    if name == "fact" and op.get("group") == "dates-found" and op.get("on"):
        return {
            "ask": FACT_DATE,
            "item": " ".join(str(op.get("text") or "").split()),
            "value": str(op["on"]),
            "day": op.get("on_kind"),
            "quote": quote,
            **_told_in(view, op, request),
        }
    if name in ("action.move", "action.part"):
        found = view.get("action", op.get("id", ""))
        if found is None:
            return None
        ask = MOVE if name == "action.move" else PART
        return {"ask": ask, "item": _text(found), "quote": quote, **_ending(people, found, op, reporter)}
    if name in ("action.close", "question.done"):
        kind = "action" if name == "action.close" else "question"
        found = view.get(kind, op.get("id", ""))
        if found is None:
            return None
        shown = {"ask": CLOSE, "item": _text(found), "quote": quote}
        if kind == "question":
            return {**shown, "value": " ".join(str(op.get("answer") or "").split()) or None}
        return shown | _ending(people, found, op, reporter)
    if name == "record.set" and op.get("kind") in ("fact", "action") and op.get("field") == "remind_at":
        found = view.get(op["kind"], op.get("id", ""))
        if found is None:
            return None
        before = found.data.get("remind_at")
        day = found.data.get("on") or found.data.get("due")
        return {
            "ask": REMIND,
            "item": _text(found),
            "value": str(op.get("value")),
            "from_value": str(before) if before else None,
            "day": str(day) if day else None,
            "quote": quote,
        }
    if name == "record.set" and op.get("kind") == "action" and op.get("field") == "effort_minutes":
        found = view.get("action", op.get("id", ""))
        if found is None:
            return None
        before = found.data.get("effort_minutes")
        return {
            "ask": EFFORT,
            "item": _text(found),
            "value": str(op.get("value")),
            "from_value": str(before) if before else None,
            "quote": quote,
        }
    if name == "record.set" and op.get("kind") == "action" and op.get("field") in ("due", "owners", "owner"):
        found = view.get("action", op.get("id", ""))
        if found is None:
            return None
        if op["field"] == "due":
            return {
                "ask": DATE,
                "item": _text(found),
                "value": str(op.get("value")),
                "from_value": str(found.data["due"]) if found.data.get("due") else None,
                "quote": quote,
            }
        value = op.get("value")
        first = value[0].get("person") if isinstance(value, list) and value and isinstance(value[0], dict) else value
        resolved = people.resolve(str(first)).person if first else None
        owners = found.data.get("owners") or []
        return {
            "ask": OWNER,
            "item": _text(found),
            "to_name": people.name(resolved) if resolved else None,
            "from_value": people.name(owners[0]["person"]) if owners else None,
            "quote": quote,
        }
    if name == "action.owners":
        found = view.get("action", op.get("id", ""))
        if found is None:
            return None
        named = [(people.resolve(str(o)).person, o) for o in op.get("owners") or []]
        return {
            "ask": OWNER,
            "item": _text(found),
            "to_name": ", ".join(people.name(p) if p else " ".join(str(o).split()) for p, o in named) or None,
            "from_value": ", ".join(people.name(o["person"]) for o in found.data.get("owners") or []) or None,
            "quote": quote,
        }
    if name == "question.move":
        found = view.get("question", op.get("id", ""))
        target = people.resolve(op.get("to", "")).person
        if found is None or not target:
            return None
        return {
            "ask": ROUTING,
            "item": _text(found),
            "to_name": people.name(target),
            "from_value": people.name(found.data["to"]),
            "quote": quote,
        }
    if name in ("action.drop", "question.drop"):
        kind = "action" if name == "action.drop" else "question"
        found = view.get(kind, op.get("id", ""))
        if found is None:
            return None
        told, on = _told(view, people, found, cfg)
        shown = {"ask": DROP, "item": _text(found), "told": told, "told_on": on, "quote": quote}
        if kind == "question":
            return shown
        return shown | {"drop_notes": _notes(view, people, found, cfg)} | _ending(people, found, op, reporter)
    return None


def noted_waits(view: Any, cfg: Any, store: Any, about: tuple[str, str], *, asked: bool = False) -> str:
    """Why a change read from the person's note waits because of the record they typed it on: what that record is, where
    its words came from, and, on an entry of a connected calendar, that the note doesn't ask for the change itself.
    `asked` is for a change the note does ask for, which waits all the same."""
    from engine import sides
    from engine.id_words import kind_words
    from engine.origin import kept_from_calendar

    record = view.get(*about)
    item = kind_words(about[0])
    named = not asked and record is not None and kept_from_calendar(view, record)
    return sides.word(cfg, "held.noted.named" if named else "held.noted").format(
        item=item[:1].upper() + item[1:], where=_where_from(view, cfg, store, record)
    )


def _where_from(view: Any, cfg: Any, store: Any, record: Any) -> str:
    """Where the outside words of a record came from. One made from a note of the person's own says so, and where the
    item they typed that note on came from: their own words are never said to have come in."""
    from engine import handled, sides
    from engine.origin import kept_from_calendar

    note = sides.word(cfg, "held.noted.from.note")
    lead, seen = "", set()
    while record is not None and record.id not in seen:
        seen.add(record.id)
        if kept_from_calendar(view, record):
            return lead + sides.word(cfg, "held.noted.from.calendar")
        source = view.get("source", record.data["source"]) if record.data.get("source") else None
        kind = str(source.data.get("kind") or "") if source is not None else ""
        if kind.startswith("watched:"):
            where = handled.item_kind_of_connector(kind.removeprefix("watched:"), handled.declared(store))
            return lead + sides.word(cfg, f"held.noted.from.{where}")
        if kind == "pasted" or (source is not None and source.data.get("trust") != "trusted"):
            return lead + sides.word(cfg, "held.noted.from.pasted")
        worded_outside = kind.startswith("note:") and record.id in view.created_untrusted(record.kind)
        about = _typed_on(view, record) if worded_outside else None
        if about is None:
            break
        lead, record = f"{note} ", view.get(*about)
    return lead + sides.word(cfg, "held.noted.from.other")


def _typed_on(view: Any, record: Any) -> tuple[str, str] | None:
    """The item the person typed the note on that a record was made from, or None. An occurrence of a repeating to-do
    was made from the note its first one was."""
    first = record.data.get("occurrence_of") or record.id
    _, request_id = view.creations(record.kind).get(first, (None, None))
    request = view.get("request", request_id) if request_id else None
    about = (request.data.get("about") or {}) if request is not None else {}
    return (about["kind"], about["id"]) if about.get("kind") and about.get("id") else None


def reason_of(outcome: dict[str, Any]) -> str | None:
    """Why a held op waits, in the words of today's checks: a hold made before the wording changed shows the same
    reason as one made now. Another kind of hold keeps the reason it was given."""
    from engine.applier import (
        ENDING_WAITS,
        FACT_REPLACE_WAITS,
        INFERENCE_WAITS,
        MADE_WAITS,
        REACHED_WAITS,
        SET_BY_YOU_WAITS,
    )

    words = {
        "inference-confirm": INFERENCE_WAITS,
        "ending-confirm": ENDING_WAITS,
        "reached-confirm": REACHED_WAITS,
        "outside-replaces": FACT_REPLACE_WAITS,
        "made-confirm": MADE_WAITS,
        "set-by-you": SET_BY_YOU_WAITS,
    }
    problems = outcome.get("problems") or []
    # A change that waits because of the record a note was typed on was given its own words, which name that record.
    found = [words.get(p["check"]) or p["message"] for p in problems if p.get("check") in {*words, "noted-confirm"}]
    return "; ".join(dict.fromkeys(found)) if found else _plain_reason(outcome.get("reason"))


#: What a record's field is called to the person, for the fields only the person may set.
_FIELD_WORDS = {
    "remind_at": "the reminder",
    "effort_minutes": "how long it takes",
    "priority": "the priority",
    "relation": "how they are related to you",
    "due": "the due day",
    "owners": "who owes it",
}
_PERSON_ONLY = re.compile(r"^only you can set (\w+) on a (\w+)$")


def _plain_reason(reason: str | None) -> str | None:
    """A hold's reason with a stored field name said in plain words: "only you can set remind_at on a fact" reads
    "Only you can set the reminder on a fact". Any other reason is left as it was kept."""
    found = _PERSON_ONLY.match(reason or "")
    if not found:
        return reason
    field, kind = found.groups()
    return f"Only you can set {_FIELD_WORDS.get(field, field.replace('_', ' '))} on a {kind.replace('_', ' ')}"
