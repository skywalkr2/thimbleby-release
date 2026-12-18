"""A held item as a question (design 7.6, 7.7): what the person is asked to confirm, in structured form so the screen
words it as "Close 'X'?" with a button that names the result. Only the holds that rest on an inference, that name a
day the rules found, that end or move a promise, or that would drop something that already reached someone, are shaped
here; any other hold is shown by its label. Reads only."""

from __future__ import annotations

from typing import Any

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
#: A day the rules found in the words of a message: the person is asked whether it is the right day.
FACT_DATE = "fact_date"
#: An organization the evidence doesn't settle: is it one already kept, and which, or another one.
ORGANIZATION = "organization"
#: A way to reach a saved person that an input gives: the person is asked to add it.
CONTACT = "contact"
#: A relation to the person that an input gives for someone saved: the person is asked to save it.
RELATION = "relation"
#: A sender's address for someone saved with only a name: the person is asked whether the sender is them.
SENDER = "sender"


def _text(record: Any) -> str:
    data = record.data
    return " ".join(str(data.get("text") or data.get("title") or "").split())


def _told(view: Any, people: Any, record: Any, cfg: Any = None) -> tuple[list[str], str | None]:
    """The people an action or question already reached, and the earliest day they were told. For an action, given the
    config, exactly the people a note about it goes to (`endings.told_people`): never the person themself nor anyone
    they only watch or report to."""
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
) -> dict[str, Any] | None:
    """The held op as a question, or None when it isn't one of the shaped holds: `ask` (close, date, owner, routing,
    drop, move or part), `item` (the words of what it is about), `value` (what it would change to), `from_value`
    (what it is now), `to_name`, `told` (people already reached) and `told_on`, and `quote` (the words the
    assistant rested it on). An ending of an action also says what the input says happened (see `_ending`);
    `reporter` is who said it. With `choice`, a close or a drop of an action is the one question "done by its owners, or
    no longer needed?" (`ask` is `ending`), whatever op the assistant proposed, and it carries `told` and `told_on` like
    a drop. With `cfg`, `told` is exactly the people a note about the action goes to. With `contradiction`, a rule that
    names the rules it contradicts is the question of which one wins: `item` is the new rule, `against` the words of
    each active rule it contradicts and `record` the first of them. With `organization` (the hold's `asks`), the
    question of whether the named organization is one already kept: `item` is the name and `choices` the candidates,
    each with its `id`, `name` and a `detail` (the side it is on and one mail domain its people have). A way to reach a
    saved person (`contact`, its kind in `detail_kind`), a relation (`relation`) or a sender's address for someone
    saved with only a name (`sender`, known by the hold's `reason`) names the person in `item`, the value in `value`
    and the side it is for in `side_name` (the side of the input's `request` the person is on)."""
    name = op.get("op", "")
    quote = (op.get("evidence") or {}).get("quote")
    if organization and organization.get("candidates"):
        return {
            "ask": ORGANIZATION,
            "item": organization["organization"],
            "choices": _org_choices(view, cfg, organization["candidates"]),
            "quote": quote,
        }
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
            "quote": quote,
            **_ending(people, found, {"op": "action.close"}, reporter),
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
        return shown | _ending(people, found, op, reporter) if kind == "action" else shown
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
        return shown | _ending(people, found, op, reporter) if kind == "action" else shown
    return None


def reason_of(outcome: dict[str, Any]) -> str | None:
    """Why a held op waits, in the words of today's checks: a hold made before the wording changed shows the same
    reason as one made now. Another kind of hold keeps the reason it was given."""
    from engine.applier import ENDING_WAITS, FACT_REPLACE_WAITS, INFERENCE_WAITS, REACHED_WAITS

    words = {
        "inference-confirm": INFERENCE_WAITS,
        "ending-confirm": ENDING_WAITS,
        "reached-confirm": REACHED_WAITS,
        "outside-replaces": FACT_REPLACE_WAITS,
    }
    found = [words[p["check"]] for p in outcome.get("problems") or [] if p.get("check") in words]
    return "; ".join(dict.fromkeys(found)) if found else outcome.get("reason")
