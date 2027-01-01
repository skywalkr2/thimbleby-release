"""Every step that can wait for the person, as one question (design 6.7, 7.6): what it is about by its name, the value
now and the new one, in the few shapes the screen has words for. `engine.held_ask` shapes the endings, days and owners
itself and asks here for every other op, so no step is ever shown as only "a change". A step whose record is gone, and
an add-on's own op, are asked by the label the op gives itself. Reads only."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from engine.id_words import KNOWLEDGE_KINDS, kind_words, title_of
from engine.ops import ACT_PERSON_OPS, ACT_PUBLISHER_OPS, PERSON_ONLY_OPS

#: What `ask` is for a step worded by its `step` (`queue.held.q.step.<step>` in the wording sheet).
STEP = "step"
#: A step known only by its own label: an add-on's op, or one whose record is gone.
OTHER = "other"
#: The ops only the person makes that can still wait: the ones a note of theirs may ask for, a question's new recipient,
#: and an edit read from a changed file in the synced folder.
_THEIRS_AND_HELD = {"question.mark_sent", "question.update", "question.keep_open", "question.move", "record.edit"}
#: The ops only the person, or the publisher, makes: nothing else may propose one, so none is ever held.
NEVER_HELD = (PERSON_ONLY_OPS - _THEIRS_AND_HELD) | ACT_PUBLISHER_OPS | ACT_PERSON_OPS
#: The ops whose own label is the whole of what there is to ask: they keep a list the assistant made, or put its own
#: reminder on the calendar, and change nothing the person wrote.
LABELLED = frozenset(
    {"week.read", "week.goals", "area.offer", "person.offer", "reminder.entry", "request.needs_side", "fact.join"}
)

#: The fields of a record that name another record, with the kind they name.
_NAMES = {"event": "event", "series": "series", "parent": "project", "project": "project", "org": "organization"}


def _line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _item(view: Any, kind: str, record_id: Any) -> dict[str, Any] | None:
    """The record a step is about: its name, id and kind; None when it isn't there."""
    record = view.get(kind, record_id) if isinstance(record_id, str) and record_id else None
    if record is None:
        return None
    data = record.data
    name = _line(data.get("text") if kind == "action" else data.get("title") or data.get("name")) or title_of(data)
    return {"item": name or kind_words(kind), "record": record.id, "record_kind": kind}


def _data(view: Any, kind: str, record_id: Any) -> dict[str, Any]:
    record = view.get(kind, record_id) if isinstance(record_id, str) and record_id else None
    return record.data if record is not None else {}


def _names(people: Any, who: Any) -> str:
    """People as they are read, in one line: each by name when known, else as written."""
    found = []
    for each in who or []:
        named = each.get("person") if isinstance(each, dict) else each
        person = people.resolve(str(named)).person if named else None
        found.append(people.name(person) if person else _line(named))
    return ", ".join(x for x in found if x)


def value_of(view: Any, people: Any, field: str, value: Any) -> str | None:
    """A field's value as words: a record or a person by name, a list joined; None for nothing, or for a value that has
    no words of its own."""
    if value is None or value == "" or value == [] or isinstance(value, dict):
        return None
    if field in ("owner", "owners", "to"):
        return _names(people, value if isinstance(value, list) else [value]) or None
    if isinstance(value, list):
        return ", ".join(_line(v) for v in value if isinstance(v, str | int | float)) or None
    if field in _NAMES or field in ("side", "sides"):
        record = view.get(_NAMES.get(field, "project"), str(value))
        return (title_of(record.data) if record is not None else None) or _line(value)
    return _line(value)


def _set(view: Any, people: Any, kind: str, record_id: Any, field: str, value: Any) -> dict[str, Any] | None:
    about = _item(view, kind, record_id)
    if about is None:
        return None
    if (kind, field) == ("person", "org") and value and not _data(view, kind, record_id).get(field):
        about["item"] = people.name(record_id)
        return {"step": "works_for", **about, "value": value_of(view, people, field, value)}
    new = value_of(view, people, field, value)
    now = value_of(view, people, field, _data(view, kind, record_id).get(field))
    unsaid = new is None and value not in (None, "", [])  # a value with no words of its own
    step = "edit" if unsaid else "set" if new is not None else "clear"
    return {"step": step, **about, "field": field, "value": new, "from_value": now}


def _edit(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    fields = op.get("fields") or {}
    ref = op.get("record") or {}
    if len(fields) == 1:
        ((field, value),) = fields.items()
        return _set(view, people, ref.get("kind", ""), ref.get("id"), field, value)
    about = _item(view, ref.get("kind", ""), ref.get("id"))
    if about is None or not fields:
        return None
    if fields.get("start"):  # the two ends of an entry's time, moved together
        before = _line(_data(view, ref["kind"], ref["id"]).get("start")) or None
        return {"step": "event_move", **about, "value": _line(fields["start"]), "from_value": before}
    return {"step": "edit", **about, "field": next(iter(fields))}


def _known(view: Any, record_id: Any) -> str:
    """The kind of entry an op that names one of several kinds of knowledge means."""
    return next((k for k in KNOWLEDGE_KINDS if view.get(k, str(record_id)) is not None), KNOWLEDGE_KINDS[0])


#: The fields of an entry the assistant learned that a change can carry, each a question of its own.
_UPDATED = ("text", "meaning", "guard", "applies_to", "confidence", "project", "id_patterns")


def _update(kind: str) -> Callable[..., dict[str, Any] | None]:
    def shape(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
        named = [f for f in _UPDATED if op.get(f) is not None]
        if named == ["text", "meaning"]:
            named = ["meaning"]  # the entry's words say its meaning again, so the meaning is what changes
        if len(named) == 1 and not isinstance(op[named[0]], dict):
            return _set(view, people, kind, op.get("id"), named[0], op[named[0]])
        about = _item(view, kind, op.get("id"))
        if about is None or not named:
            return None
        return {"step": "applies", **about} if named == ["applies_to"] else {"step": "edit", **about, "field": named[0]}

    return shape


def _relearn(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    """A lesson that would say something else from now on: one question for its words, the check it makes and what it
    applies to, asked by the new words, since those are what the person decides on."""
    about = _item(view, "lesson", op.get("id"))
    if about is None:
        return None
    had = _data(view, "lesson", op.get("id"))
    found = [
        {**about, "step": step, "item": _line(op[name]), "from_value": _line(had.get(name)) or None}
        for name, step in (("text", "relearn"), ("guard", "relearn_check"))
        if op.get(name)
    ]
    if op.get("applies_to") is not None:
        found.append({"step": "applies", **about})
    if not found:
        return None
    first, *others = found
    return {**first, "comes_with": [{"ask": STEP, **o} for o in others]} if others else first


def _question(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    named = [f for f in ("title", "text") if op.get(f) is not None]
    return _set(view, people, "question", op.get("id"), named[0], op[named[0]]) if named else None


def _on(step: str, kind: str, key: str = "id", **more: Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]):
    """A step about one record that is there, with more values each read from the op and the record."""

    def shape(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
        about = _item(view, kind, op.get(key))
        if about is None:
            return None
        data = _data(view, kind, op.get(key))
        return {"step": step, **about, **{name: read(view, people, op, data) for name, read in more.items()}}

    return shape


def _new(step: str, key: str = "text", **more: Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]):
    """A step that adds something: named by its own words."""

    def shape(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
        item = _line(op.get(key))
        return (
            {"step": step, "item": item, **{n: read(view, people, op, {}) for n, read in more.items()}}
            if item
            else None
        )

    return shape


def _op(key: str) -> Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]:
    return lambda view, people, op, data: _line(op.get(key)) or None


def _had(key: str) -> Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]:
    return lambda view, people, op, data: _line(data.get(key)) or None


def _title(kind: str, key: str) -> Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]:
    return lambda view, people, op, data: (_item(view, kind, op.get(key)) or {}).get("item")


def _event_set(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    # When an entry starts and ends is one thing to answer: its time. Only a new end is asked as its end.
    if op.get("start") or not op.get("end"):
        return _on("event_move", "event", value=_op("start"), from_value=_had("start"))(view, people, op)
    return _on("event_end", "event", value=_op("end"), from_value=_had("end"))(view, people, op)


def _ending_in(number: Any) -> str | None:
    """A tracking or order number as a question says it: its last characters, enough to tell two apart. The whole number
    is only ever on the delivery's own page."""
    text = _line(number)
    return text[-6:] or None


def delivery(view: Any, cfg: Any, op: dict[str, Any], entry_id: str | None) -> dict[str, Any] | None:
    """What a mail or a carrier's page would change on a delivery that is on the schedule, or None when it isn't there:
    the number or carrier that differs from the one kept first, as the one thing only the person can say, then the day
    and how far it has got. The first is the question; the others come in with the same yes (`comes_with`)."""
    from engine import deliveries, delivery_tracking

    new = op["delivery"]
    entry = view.get("event", entry_id) if entry_id else None
    if entry is None:
        entry = deliveries.match(view.list("event"), new.get("order"), new.get("tracking"))
    kept = (entry.data.get("delivery") if entry is not None else None) or None
    if kept is None or entry.data.get("cancelled"):
        return None
    about = {**(_item(view, "event", entry.id) or {}), "item": deliveries.entry_title(entry.data), "ask": STEP}
    changes: list[dict[str, Any]] = []
    for part in ("tracking", "order"):
        if kept.get(part) and new.get(part) and not deliveries.same_number(kept[part], new[part]):
            numbers = {"value": _ending_in(new[part]), "from_value": _ending_in(kept[part])}
            changes.append({"step": f"delivery_{part}", **numbers})
    there, given = kept.get("carrier"), new.get("carrier")
    if there and given and not (cfg is not None and delivery_tracking.same_carrier(cfg, there, given)):
        changes.append({"step": "delivery_carrier", "value": _line(given), "from_value": _line(there)})
    start = _line(op.get("start"))
    if start and (start != _line(entry.data.get("start")) or not kept.get("dated", True)):
        # A parcel with no day yet stands on the day its mail came, which is no day to move it from.
        before = _line(entry.data.get("start")) if kept.get("dated", True) else None
        changes.append({"step": "event_move", "value": start, "from_value": before})
    if new.get("status") != kept.get("status") and new.get("status") in ("out_for_delivery", "arrived"):
        changes.append({"step": f"delivery_{'arrived' if new['status'] == 'arrived' else 'out'}"})
    # What the entry has none of is said as well: first when the person had taken another off, which is why it asks.
    gone = deliveries.taken_out(view, entry)
    for part in ("carrier", "order", "tracking"):
        given = new.get(part)
        if kept.get(part) or not given:
            continue
        value = _line(given) if part == "carrier" else _ending_in(given)
        changes.insert(0 if part in gone else len(changes), {"step": f"delivery_{part}", "value": value})
    if not changes:
        return {**about, "step": "edit", "field": "delivery"}
    first, *others = ({**about, **change} for change in changes)
    return {**first, "comes_with": others} if others else first


def _agenda(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    kind = "event" if op.get("event") else "series"
    about = _item(view, kind, op.get(kind))
    put = next((_item(view, k, op[k]) for k in ("action", "question", "note") if op.get(k)), None)
    what = (put or {}).get("item") or _line(op.get("text"))
    return {"step": "agenda", **about, "value": what} if about and what else None


def _repeat(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    stops = not (op.get("rule") or op.get("phrase"))
    said = lambda view, people, op, data: _line(op.get("words") or op.get("phrase")) or None  # noqa: E731
    return _on("repeat_stop" if stops else "repeat", "action", value=said)(view, people, op)


def _role(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    who = lambda view, people, op, data: _names(people, [op.get("person")])  # noqa: E731
    return _on(f"role_{op.get('role')}", "project", "project", to_name=who)(view, people, op)


def _away(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    person = people.resolve(str(op.get("person") or "")).person
    if not person or not op.get("start"):
        return None
    return {
        "step": "away_gone" if op.get("gone") else "away",
        "item": people.name(person),
        "record": person,
        "record_kind": "person",
        "value": str(op["start"]),
        "until": str(op["end"]) if op.get("end") and op["end"] != op["start"] else None,
    }


def _stage(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    ref = op.get("record") or {}
    about = _item(view, ref.get("kind", ""), ref.get("id"))
    if about is None:
        return None
    before = _line(_data(view, ref["kind"], ref["id"]).get("stage")).replace("_", " ").replace("-", " ") or None
    return {
        "step": "stage",
        **about,
        "value": _line(op.get("to")).replace("_", " ").replace("-", " "),
        "from_value": before,
    }


def _of_record(step: str) -> Callable[..., dict[str, Any] | None]:
    def shape(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
        ref = op.get("record") or {}
        about = _item(view, ref.get("kind", ""), ref.get("id"))
        return {"step": step, **about} if about else None

    return shape


def _fact(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    old = _item(view, "fact", op.get("supersedes"))
    if old is None:
        return _new("fact")(view, people, op)
    return {
        "step": "fact_replace",
        "item": _line(op.get("text")),
        "from_value": _line(_data(view, "fact", old["record"]).get("text")),
    }


def _draft(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    target = op.get("target") or {}
    parts = op.get("parts") or {}
    who = ", ".join(
        _names(people, [r["person"]]) if r.get("person") else _line(r.get("address"))
        for r in target.get("recipients") or []
        if r.get("person") or r.get("address")
    )
    said = _line(parts.get("subject") or target.get("title") or next(iter(parts.values()), ""))
    if not (who or said):
        return None
    return {"step": "draft_to" if who and said else "draft", "item": said or who, "to_name": who or None}


def _series_link(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    step = "series_link" if op.get("series") else "series_unlink"
    return _on(step, "event", "event", value=_title("series", "series"))(view, people, op)


def _joined(key: str) -> Callable[[Any, Any, dict[str, Any], dict[str, Any]], Any]:
    return lambda view, people, op, data: _names(people, op.get(key)) or None


def _list(step: str, new: str, old: str | None = None) -> Callable[..., dict[str, Any] | None]:
    def shape(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
        return {
            "step": step,
            "item": _line(op.get("list")).replace("-", " ").replace("_", " "),
            "value": _line(op.get(new)),
            "from_value": _line(op.get(old)) if old else None,
        }

    return shape


def _setting(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    if op.get("value") is None:
        return None  # no value to name: asked by the step's own label
    return {
        "step": "setting",
        "item": _line(op.get("setting")).replace("_", " "),
        "value": value_of(view, people, "", op.get("value")),
    }


def _retire(view: Any, people: Any, op: dict[str, Any]) -> dict[str, Any] | None:
    return _on("forget", _known(view, op.get("id")))(view, people, op)


#: How each op that can wait is asked, beside the ones `held_ask` shapes itself. A new op joins this table (or the
#: ones never held, or known by their own label): `tests/test_held_steps.py` lists any that doesn't.
SHAPES: dict[str, Callable[[Any, Any, dict[str, Any]], dict[str, Any] | None]] = {
    "note": _new("note"),
    "fact": _fact,
    "event.add": _new("event_add", "title", value=_op("start")),
    "event.set": _event_set,
    "event.guests": _on("guests", "event", value=_joined("people")),
    "event.cancel": _on("event_cancel", "event", value=_had("start")),
    "series.add": _new("series_add", "title", value=_op("repeats")),
    "series.link": _series_link,
    "agenda.add": _agenda,
    "record.set": lambda view, people, op: _set(view, people, op["kind"], op.get("id"), op["field"], op.get("value")),
    "record.edit": _edit,
    "record.log": _on("log", "project", "project", value=_op("text")),
    "record.delete": _of_record("delete"),
    "action.add": _new("action_add", value=_op("due"), to_name=_joined("owners")),
    "action.hold": _on("hold", "action", value=_op("waiting_for"), until=_op("until")),
    "action.unhold": _on("unhold", "action", value=_op("due"), from_value=_had("due")),
    "action.tie": _on("tie", "action", value=_title("event", "event"), from_value=_had("due")),
    "action.repeat": _repeat,
    "action.news": _on("news", "action", value=_op("text")),
    "question.add": _new(
        "question_add", "title", to_name=lambda v, people, op, d: _names(people, [op.get("to")]) or None
    ),
    "question.update": _question,
    "question.keep_open": _on("still_open", "question"),
    "question.mark_sent": _on("mark_sent", "question"),
    "person.away": _away,
    "away.read": _away,
    "person.stance": _on("stance", "person", value=_op("stance")),
    "stage.move": _stage,
    "project.add": _new("project_add", "name"),
    "project.role": _role,
    "file.add": _new("file_add", "name"),
    "text.propose": _of_record("text"),
    "text.draft": _of_record("text"),
    "answer": _new("answer"),
    "setting.propose": _setting,
    "list.add": _list("list_add", "value"),
    "list.rename": _list("list_rename", "to", "value"),
    "list.merge": _list("list_merge", "into", "value"),
    "list.retire": _list("list_retire", "value"),
    "mail.restore": _on("restore", "snapshot", "snapshot"),
    "work.draft": _on("work_draft", "action"),
    "source.limit": _on("limit", "source", value=_joined("people")),
    "rule.add": _new("rule_add"),
    "rule.retire": _on("rule_retire", "rule"),
    "report.draft": _new("report", "title"),
    "lesson.add": _new("learn"),
    "glossary.add": _new("learn"),
    "routing.add": _new("learn"),
    "style.add": _new("learn"),
    "lesson.update": _relearn,
    "glossary.update": _update("glossary_entry"),
    "knowledge.retire": _retire,
    "act.draft": _draft,
    "act.approve": _on("approve", "act"),
}

#: Every `step` the screen has words for.
STEPS = frozenset(
    [
        "set",
        "clear",
        "edit",
        "works_for",
        "applies",
        "event_add",
        "event_move",
        "event_end",
        "event_cancel",
        "delivery_tracking",
        "delivery_order",
        "delivery_carrier",
        "delivery_out",
        "delivery_arrived",
        "guests",
        "series_add",
        "series_link",
        "series_unlink",
        "agenda",
        "log",
        "delete",
        "action_add",
        "hold",
        "unhold",
        "tie",
        "repeat",
        "repeat_stop",
        "news",
        "question_add",
        "still_open",
        "mark_sent",
        "away",
        "away_gone",
        "stance",
        "stage",
        "project_add",
        "role_run",
        "role_design",
        "role_watch",
        "file_add",
        "text",
        "answer",
        "setting",
        "list_add",
        "list_rename",
        "list_merge",
        "list_retire",
        "restore",
        "work_draft",
        "limit",
        "rule_add",
        "rule_retire",
        "report",
        "learn",
        "relearn",
        "relearn_check",
        "forget",
        "draft",
        "draft_to",
        "approve",
        "note",
        "fact",
        "fact_replace",
        "other",
    ]
)


def describe(view: Any, people: Any, op: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    """A held step as one question: its `step`, the `item` it is about and the values it would change. One with no
    shape of its own, or whose record is gone, is asked by its `label`."""
    shape = SHAPES.get(op.get("op", ""))
    found = shape(view, people, op) if shape is not None else None
    if found is None or not found.get("item"):
        words = next((_line(op[k]) for k in ("text", "title", "name", "full_name", "answer") if op.get(k)), "")
        found = {"step": OTHER, "item": _line(label) or words or _named_label(op)}
    return {"ask": STEP, **{k: v for k, v in found.items() if v is not None}}


def _named_label(op: dict[str, Any]) -> str:
    """The op's own words for itself, for a step kept with no label: its name, read as words."""
    return _line(str(op.get("op") or "").rsplit("/", 1)[-1].replace(".", " ").replace("_", " ")).capitalize()


#: The ops that carry several things the person may answer apart, each as the fields that go together.
_PARTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "question.update": (("title",), ("text",)),
    "glossary.update": (("text", "meaning"), ("confidence",), ("project",), ("id_patterns",), ("applies_to",)),
}

#: The two ends of a calendar entry's time: moving it changes both, and is one question.
_ONE_TIME = ("start", "end")


def parts(op: Any) -> list[Any]:
    """A step that would change several fields, as one step for each, so each is asked and answered on its own; the step
    itself, alone, when it changes one. The day and time of a calendar entry are one thing."""
    if op.op == "record.edit":
        times = {k: v for k, v in op.fields.items() if k in _ONE_TIME}
        each = [{k: v} for k, v in op.fields.items() if k not in times or len(times) < 2]
        each += [times] if len(times) > 1 else []
        return [op.model_copy(update={"fields": fields}) for fields in each] or [op]
    groups = [[f for f in fields if getattr(op, f, None) is not None] for fields in _PARTS.get(op.op, ())]
    groups = [g for g in groups if g]
    if len(groups) < 2:
        return [op]
    every = [f for g in groups for f in g]
    return [op.model_copy(update={f: None for f in every if f not in kept}) for kept in groups]
