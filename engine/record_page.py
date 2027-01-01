"""What a record's page shows (design 7.14): its name, its details in the order its type declares them with every
reference resolved to a name, what is still open with it, and what happened to it, newest first. Also the counts the
Projects and People tables show beside each row. Reads only."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from typing import Any, Literal, get_args, get_origin
from zoneinfo import ZoneInfo

from engine import activity as activity_lines
from engine import agenda as agenda_module
from engine import closes, entry_ties, person_facts, question_sent, repeats, sides
from engine.entry_state import stands
from engine.facts import told_by_person, told_words
from engine.followups import ABOUT_THE_APP, ROUTING
from engine.history import changes_for_person
from engine.local_day import day_text
from engine.names import render_owner
from engine.origin import origins
from engine.records import path_field, ref_fields, soft_ref_paths, values_at
from engine.texts import long_text_fields
from engine.who_is import asked_for_todos, may_change

ACTIVITY_MAX = 60
# The op the workspace's own start writes its first records with (the person, the personal project).
SETUP_OP = "init"
COMPLETED_MAX = 50
_NAME_FIELDS = ("full_name", "name", "title", "text")
_HIDDEN = {
    "id",
    "stage",
    "ext",
    "aliases",
    "alias_sides",
    "stands_for",
    "agenda",
    "filed_by",
    "repeat",
    "occurrence_of",
    "repeat_day",
    "numbers",
}

#: The ops that only write fields: several of them in one change are that one change.
_WRITES = {"record.edit", "record.set", "record.tidy"}
#: Fields that only say how another one is known. A change that wrote others too is named by those.
_HOW_KNOWN = {
    "alias_sides",
    "basis",
    "by_kind",
    "cant_wait",
    "due_by_person",
    "due_check",
    "due_event",
    "due_words",
    "evidence",
    "filed_by",
    "more_evidence",
    "name_verified",
    "reply_from",
    "reply_needs",
    "reply_reviewed",
    "source",
}


def display_name(data: dict[str, Any]) -> str:
    """The name a record is shown by: its full name, name, title or text (never its id). A delivery's name never holds
    its tracking number."""
    if data.get("delivery") and data.get("title"):
        from engine import deliveries

        return deliveries.entry_title(data)
    for field in _NAME_FIELDS:
        if data.get(field):
            return str(data[field])
    return ""


def _type_of(annotation: Any) -> str:
    """How a field's value is shown: date, number, bool, enum, list, map or text."""
    args = [a for a in get_args(annotation) if a is not type(None)]
    origin = get_origin(annotation)
    if origin is Literal:
        return "enum"
    if origin in (list, tuple, set):
        return "list"
    if origin is dict:
        return "map"
    if args and origin is not None and origin not in (list, dict):
        inner = [_type_of(a) for a in args]
        return next((t for t in inner if t != "text"), "text")
    if annotation in (date, datetime):
        return "date"
    if annotation is bool:
        return "bool"
    if annotation in (int, float):
        return "number"
    return "text"


def page(
    store: Any,
    kind: str,
    record_id: str,
    *,
    pm: str | None,
    owner_format: str = "{full_name}",
    today: date | None = None,
    here: ZoneInfo | None = None,
    second_move_days: int = 14,
    cfg: Any | None = None,
) -> dict[str, Any] | None:
    view = store.read()
    record = view.get(kind, record_id)
    model = store.plugins.records.get(kind) if hasattr(store, "plugins") else None
    if record is None or model is None:
        return None
    data = record.data
    names: dict[tuple[str, str], str] = {}

    def name_of(ref_kind: str, ref_id: str) -> str:
        key = (ref_kind, ref_id)
        if key not in names:
            target = view.get(ref_kind, ref_id, include_deleted=True)
            names[key] = display_name(target.data) if target is not None else ""
        return names[key]

    def place(project_id: str | None) -> tuple[str | None, str | None]:
        """The project's name and, when it is a side (a group, design 6.32), the side's name instead, never both."""
        if not project_id:
            return None, None
        side = sides.side_name_of(view, cfg, project_id) if cfg is not None else None
        return (None, side) if side is not None else (name_of("project", project_id), None)

    def removed(ref_kind: str, ref_id: str) -> bool:
        """Whether the record a reference names is gone (only a reference that doesn't block deleting can be)."""
        target = view.get(ref_kind, ref_id, include_deleted=True)
        return target is None or target.deleted

    def owner_of(entry: dict[str, Any], item: dict[str, Any] | None = None) -> str:
        person = view.get("person", entry["person"], include_deleted=True)
        side = person_facts.side_of(view, item) if item is not None else None
        team = entry.get("team") or (person_facts.value(person.data, "team", side) if person is not None else None)
        return render_owner(owner_format, name_of("person", entry["person"]), name_of("team", team) if team else None)

    refs = ref_fields(model)
    soft = soft_ref_paths(model)
    long_text = set(long_text_fields(model))
    details = []
    for field, info in model.model_fields.items():
        if field in _HIDDEN or field in long_text or field not in data:
            continue
        value = data[field]
        if value in (None, "", [], {}) or field in _NAME_FIELDS[:2]:
            continue
        found = []
        for path, target in refs:
            if path_field(path) == field:
                for v in values_at({field: value}, path):
                    if isinstance(v, str):
                        gone = path in soft and removed(target, v)
                        found.append(
                            {"kind": target, "id": v, "name": "" if gone else name_of(target, v), "removed": gone}
                        )
        if not found:
            found = _ids_named(view, store, value, name_of)
        if field == "title" and data.get("delivery"):
            value = display_name(data)  # a delivery's words never carry its tracking number
        details.append({"field": field, "value": value, "type": _type_of(info.annotation), "refs": found})

    actions, questions = _open_with(view, kind, record_id, pm, cfg)
    action_origin = origins(view, "action", [a.id for a in actions])
    question_origin = origins(view, "question", [q.id for q in questions])

    def meeting(entry: dict[str, Any]) -> dict[str, Any]:
        return _meeting(view, entry, today, here)

    return {
        "kind": kind,
        "id": record.id,
        "version": record.version,
        "name": told_words(view, cfg, data, pm) if kind == "fact" else display_name(data),
        "details": details,
        "open_actions": [
            {
                "id": a.id,
                "text": a.data["text"],
                "due": str(a.data["due"]) if a.data.get("due") else None,
                "owners": [owner_of(o, a.data) for o in a.data.get("owners") or []],
                "project": a.data.get("project"),
                "project_name": place(a.data.get("project"))[0],
                "side_name": place(a.data.get("project"))[1],
                "origin": action_origin[a.id],
                **meeting(a.data),
            }
            for a in actions
        ],
        "open_questions": [
            {
                "id": q.id,
                "title": q.data["title"],
                "to": q.data.get("to"),
                "to_name": name_of("person", q.data["to"]) if q.data.get("to") else None,
                "status": q.data.get("status"),
                "unsent": question_sent.unsent(q.data, pm),
                "kind": q.data.get("kind"),
                "origin": question_origin[q.id],
                **meeting(q.data),
            }
            for q in questions
        ],
        "completed_actions": _completed(view, kind, record_id, name_of, place, here),
        "facts": facts_about(view, kind, record_id, pm, cfg),
        "fact_source": fact_source(view, record, here, pm) if kind == "fact" else None,
        "may_change": may_change(view, record) if kind == "question" else None,
        "filed": sides.filed_view(view, cfg, kind, record) if cfg is not None else None,
        "agenda": _agenda(view, record, today, here),
        "tie": entry_ties.view_of(view, record, here) if kind == "action" else None,
        "repeat": repeats.view_of(data.get("repeat")) if kind == "action" else None,
        "asked_who": asked_for_todos(view).get(record_id) if kind == "action" else None,
        "earlier_occurrences": repeats.earlier_occurrences(view, record)
        if kind == "action" and (data.get("repeat") or data.get("occurrence_of"))
        else [],
        "activity": _activity(view, kind, record_id, actions, questions, name_of, pm, second_move_days, here, place),
    }


def facts_about(view: Any, kind: str, record_id: str, pm: str | None = None, cfg: Any = None) -> list[dict[str, Any]]:
    """The facts recorded about this record (a fact's `about` names it), that no newer fact replaces: the ones that
    matter most first, then the newest. One the person told is marked as theirs, and all are said to them."""
    # The record's own facts, and for each the facts that replace it, matched in the database: the other facts are
    # never parsed.
    mine = [f for f in view.find("fact", {"about": record_id}) if not view.find("fact", {"supersedes": f.id})]
    mine.sort(
        key=lambda f: (
            not f.data.get("key"),
            -(date.fromisoformat(str(f.data["as_of"])).toordinal() if f.data.get("as_of") else 0),
            f.id,
        )
    )
    return [
        {
            "id": f.id,
            "text": told_words(view, cfg, f.data, pm),
            "as_of": str(f.data["as_of"]) if f.data.get("as_of") else None,
            "key": bool(f.data.get("key")),
            "said_by": _said_by(view, f.data),
            "by_you": told_by_person(f.data, pm),
        }
        for f in mine
    ]


def _said_by(view: Any, data: dict[str, Any]) -> str | None:
    """The name of who said a fact when it is one person's claim (`basis` said), so the line keeps whose word it is."""
    if data.get("basis") != "said" or not data.get("said_by"):
        return None
    person = view.get("person", data["said_by"], include_deleted=True)
    return str(person.data["full_name"]) if person is not None else None


def _agenda(view: Any, record: Any, today: date | None, here: ZoneInfo | None) -> list[dict[str, Any]]:
    """What is to be taken up at a calendar entry or a series: its agenda items (a calendar entry that is its series'
    next meeting has the series' after its own)."""
    if record.kind == "event" and today is not None and here is not None:
        return agenda_module.for_entry(view, record, today, here)
    if record.kind in ("event", "series"):
        return agenda_module.lines(view, record.kind, record.id)
    return []


def _ids_named(view: Any, store: Any, value: Any, name_of: Any) -> list[dict[str, str]]:
    """The records a field's value names by id when the record's type doesn't declare the field a reference: a string
    (or a list of strings) that is exactly the id of a record that exists. Ids are never shown."""
    from engine.learn import kind_of_id

    found = []
    for item in value if isinstance(value, list) else [value]:
        kind = kind_of_id(store.plugins.records, item) if isinstance(item, str) else None
        if kind is not None and view.get(kind, item, include_deleted=True) is not None:
            found.append({"kind": kind, "id": item, "name": name_of(kind, item)})
    return found


def _meeting(view: Any, data: dict[str, Any], today: date | None, here: ZoneInfo | None) -> dict[str, Any]:
    """The meeting an item is for: its series and the day of the instance it sits on (the series' next one when it
    names none, or one that no longer stands), for the "for Thursday's print sync" label. Empty for an item on no
    series."""
    from engine.series import next_instance, span

    series = view.get("series", data["series"]) if data.get("series") else None
    entry = view.get("event", data["event"]) if data.get("event") else None
    if series is not None and today is not None and here is not None and (entry is None or not stands(entry.data)):
        entry = next_instance(view, series.id, today, here) or entry
    days = span(entry.data, here or ZoneInfo("UTC")) if entry is not None else None
    if series is None and entry is not None and entry.data.get("series"):
        series = view.get("series", entry.data["series"])
    return {
        "series": series.id if series is not None else None,
        "series_title": series.data["title"] if series is not None else None,
        "meeting_on": days[0].isoformat() if days else None,
    }


def _completed(
    view: Any, kind: str, record_id: str, name_of: Any, place: Any = None, here: Any = None
) -> list[dict[str, Any]]:
    """The finished actions credited to this person (or in this project, or to this organization's people), newest
    first, each with who did the work and who said it was done. The one who only reported it is not credited."""
    if kind not in ("person", "project", "organization"):
        return []
    people = {record_id} if kind == "person" else set()
    if kind == "organization":
        people = {p for p, orgs in _at_organizations(view)[0].items() if record_id in orgs}
    found = []
    for a in view.list("action"):
        d = a.data
        if d.get("status") != "done":
            continue
        if not ((people & set(d.get("done_by") or [])) or (kind == "project" and d.get("project") == record_id)):
            continue
        closed = [row for row in view.ledger(kind="action", record_id=a.id) if closes.closing(row)]
        if place is not None:
            project_name, side_name = place(d.get("project"))
        else:
            project_name, side_name = (name_of("project", d["project"]) if d.get("project") else None), None
        found.append(
            {
                "id": a.id,
                "text": d["text"],
                "project": d.get("project"),
                "project_name": project_name,
                "side_name": side_name,
                "done_by": [name_of("person", p) for p in d.get("done_by") or []],
                "reported_by": name_of("person", d["reported_by"]) if d.get("reported_by") else None,
                "done_on": day_text(closed[-1]["at"], here or UTC) if closed else None,
            }
        )
    found.sort(key=lambda c: (c["done_on"] or "", c["id"]), reverse=True)
    return found[:COMPLETED_MAX]


def fact_source(view: Any, record: Any, here: Any = None, pm: str | None = None) -> dict[str, Any]:
    """Who a fact rests on and where it came from, for the label in its meta line: the basis (the person, someone
    else, or the assistant's inference), who said it and who reported it, the kind of input it came from and whose it
    was (never the input's own title), and the day. The day is the one the person confirmed it when they did, else the
    day it was true as of, else the day it was filed. `by_you` when it is the person's own word, and `from_you` when
    the input it came from was theirs (mail they sent), so neither is said under their name."""
    from engine.origin import origins
    from engine.titles import source_kind
    from engine.today_queue import watched_kind

    data = record.data
    source = view.get("source", data["source"]) if data.get("source") else None
    said = view.get("person", data["said_by"], include_deleted=True) if data.get("said_by") else None
    author = (
        view.get("person", source.data["author"], include_deleted=True)
        if source and source.data.get("author")
        else None
    )
    rows = view.ledger(kind="fact", record_id=record.id)
    confirmed = [r for r in rows if r["field"] == "basis" and r["version"] > 1]
    filed = day_text(rows[0]["at"], here or UTC) if rows else None
    on = (
        day_text(confirmed[-1]["at"], here or UTC)
        if confirmed
        else (str(data["as_of"]) if data.get("as_of") else filed)
    )
    reported_by = author.data["full_name"] if author is not None and (said is None or author.id != said.id) else None
    watched = (source.data.get("watched") or {}) if source is not None else {}
    kind = (
        source_kind(source.data, watched_kind=watched_kind(view, watched.get("source"), watched.get("key")))
        if source is not None
        else None
    )
    return {
        "basis": data.get("basis"),
        "by": said.data["full_name"] if said is not None else None,
        "reported_by": reported_by if data.get("basis") == "said" else None,
        "kind": kind,
        "sender": author.data["full_name"] if author is not None else None,
        "by_you": told_by_person(data, pm),
        "from_you": bool(watched.get("by_you")) or (author is not None and author.id == pm),
        "on": on,
        "title": str(source.data.get("title") or "") or None if source is not None else None,
        "origin": origins(view, "fact", [record.id])[record.id],
    }


def _at_organizations(view: Any) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """For each person, the organizations they work for or whose own mail is kept on them (`engine/companies.py`), and
    the last kind alone."""
    from engine.organizations import works_for

    there: dict[str, set[str]] = {}
    mail: dict[str, set[str]] = {}
    for p in view.list("person"):
        its_own = {p.data["stands_for"]} if p.data.get("stands_for") else set()
        if its_own:
            mail[p.id] = its_own
        if orgs := works_for(p.data) | its_own:
            there[p.id] = orgs
    return there, mail


def open_by_organization(view: Any, pm: str | None, cfg: Any | None = None) -> dict[str, tuple[list[Any], list[Any]]]:
    """The open actions and questions with each organization that has any, in one pass however many there are: what its
    people own or are asked, and what the person owes the company itself, never what they owe each of its people. With
    `cfg`, an organization on one side has only what is open there: what is on another side is never counted or listed
    with it, whoever owes it."""
    there, mail = _at_organizations(view)
    on_its_side = _on_its_side(view, cfg)
    found: dict[str, tuple[list[Any], list[Any]]] = {}
    for a in view.list("action"):
        d = a.data
        if d.get("status") not in ("open", "held"):
            continue
        owners = {o.get("person") for o in d.get("owners") or []}
        orgs = {o for p in owners for o in there.get(p, ())}
        if pm and pm in owners:
            orgs |= {o for p in {*(d.get("promised_to") or []), d.get("asker")} for o in mail.get(p, ())}
        for org in orgs:
            if on_its_side(org, "action", a.id):
                found.setdefault(org, ([], []))[0].append(a)
    for q in view.list("question"):
        if q.data.get("status") in ("open", "sent"):
            for org in there.get(q.data.get("to"), ()):
                if on_its_side(org, "question", q.id):
                    found.setdefault(org, ([], []))[1].append(q)
    for actions, _ in found.values():
        actions.sort(key=_by_due)
    return found


def _on_its_side(view: Any, cfg: Any | None) -> Callable[[str, str, str], bool]:
    """Whether an item may stand with an organization: they share a side, or one of the two is on none that is known."""
    from engine import organizations, provenance

    held: dict[str, frozenset[str]] = {}

    def asks(org: str, kind: str, item: str) -> bool:
        if cfg is None:
            return True
        if org not in held:
            record = view.get("organization", org)
            held[org] = organizations.sides_of(view, cfg, record) if record is not None else frozenset()
        return not held[org] or not provenance.elsewhere(held[org], provenance.sides_of_item(view, cfg, kind, item))

    return asks


def _by_due(a: Any) -> tuple[bool, str, str]:
    return a.data.get("due") is None, str(a.data.get("due") or ""), a.data["text"]


def _open_with(
    view: Any, kind: str, record_id: str, pm: str | None = None, cfg: Any | None = None
) -> tuple[list[Any], list[Any]]:
    """Open actions and questions with this person, in this project (or organization's people). On the page of the
    person themselves, what the app asks about its own connections is left out (it is a line on Today, not a question
    for them), and so is a question that holds an item until they say who (it is answered on the item, and is not in
    the Questions tab either), so the page and the tab count the same questions."""
    if kind not in ("person", "organization", "project"):
        return [], []
    if kind == "organization":
        return open_by_organization(view, pm, cfg).get(record_id, ([], []))
    people = {record_id} if kind == "person" else set()
    actions, questions = [], []
    for a in view.list("action"):
        d = a.data
        if d.get("status") not in ("open", "held"):
            continue
        owners = {o.get("person") for o in d.get("owners") or []}
        # Open with a person is what they own and what the person owes them (a promise made to them, a reply they asked
        # for): one list, so nothing has to be said again beside it.
        owed = bool(pm) and pm in owners and bool(people & {*(d.get("promised_to") or []), d.get("asker")})
        if (people & owners) or owed or (kind == "project" and d.get("project") == record_id):
            actions.append(a)
    for q in view.list("question"):
        d = q.data
        if d.get("status") not in ("open", "sent"):
            continue
        if kind == "person" and record_id == pm and (d.get("resolves") or {}).get("kind") in (*ABOUT_THE_APP, *ROUTING):
            continue
        # A project's questions are the ones To-dos lists for it: not one that only places a name or picks an owner.
        if kind == "project" and (d.get("resolves") or {}).get("kind") in ROUTING:
            continue
        if d.get("to") in people or (kind == "project" and record_id in (d.get("projects") or [])):
            questions.append(q)
    actions.sort(key=_by_due)
    return actions, questions


def _activity(
    view: Any,
    kind: str,
    record_id: str,
    actions: list[Any],
    questions: list[Any],
    name_of: Any,
    pm: str | None,
    second_move_days: int = 14,
    here: Any = None,
    place: Any = None,
) -> list[dict[str, Any]]:
    """What happened to the record and to what is open with it: one entry per change (its changeset, or the version it
    made when it has none), newest first, naming every field it changed. A change that only
    moves a date on an existing item is left out (it is not news; the ledger keeps it), except a second move of the
    same date within `second_move_days`, which says it moved again and since when. The making of a record is one entry
    (`made`), with every value written in the change that made it folded in: "added", or "setup" for what the workspace
    was started with. The app's own work on what it holds is bookkeeping, and so is a person's own organization set to
    one their same change just made; neither is an entry. The same change made twice within a minute is one."""
    from engine import organization_same, person_same

    entries: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    related = [("action", a.id) for a in actions] + [("question", q.id) for q in questions]
    if kind == "project":
        related += [("note", n.id) for n in view.list("note") if n.data.get("project") == record_id]
    made_in: dict[str, set[str]] = {}

    asked: dict[str, tuple[bool, str | None]] = {}

    def whose(changeset: str | None) -> tuple[bool, str | None]:
        # A change the person asked for (the ask box, a to-do) is theirs, though the assistant wrote it.
        if not changeset:
            return False, None
        if changeset not in asked:
            asked[changeset] = activity_lines.whose(view, changeset)
        return asked[changeset]

    def side_name(project: str) -> str:
        name, side = place(project) if place is not None else (name_of("project", project), None)
        return side or name or ""

    def made_with(changeset: str) -> set[str]:
        if changeset not in made_in:
            made_in[changeset] = {r["record_id"] for r in view.changes_of(changeset) if r["version"] == 1}
        return made_in[changeset]

    def unsent_of(question: str) -> str | None:
        found = view.get("question", question, include_deleted=True)
        return question_sent.unsent(found.data, pm) if found is not None else None

    # What happened to an entry that turned out to be this organization happened to it.
    was = [o.id for o in person_same.entries_of(view, record_id, kind)] if kind == "organization" else []
    for ref_kind, ref_id in [(kind, record_id), *((kind, o) for o in was), *related]:
        rows = changes_for_person(view, ref_kind, ref_id, second_move_days, here)
        if ref_id != record_id:  # two entries becoming one is said once, on the one that stayed
            rows = [r for r in rows if r["op"].partition("#")[0] != organization_same.OP]
        making = {r["changeset"] for r in rows if r["version"] == 1 and r.get("changeset")}
        made = False
        for row in rows:
            if _bookkeeping(row, made_with):
                continue
            part_of_making = row["version"] == 1 or (row.get("changeset") in making)
            if part_of_making and made:
                continue
            made = made or part_of_making
            op = row["op"].split("#")[0]
            asked_for, from_yours = whose(row.get("changeset")) if row["actor"] != "pm" else (True, None)
            key = (ref_kind, ref_id, row.get("changeset") or f"v{row['version']}", "" if op in _WRITES else op)
            entry = entries.setdefault(
                key,
                {
                    "at": str(row["at"]),
                    "kind": ref_kind,
                    "id": ref_id,
                    "name": name_of(ref_kind, ref_id),
                    "op": row["op"],
                    "fields": [],
                    "made": ("setup" if op == SETUP_OP else "added") if part_of_making else None,
                    "actor": row["actor"],
                    "details": [],
                    "by_assistant": not asked_for,
                    "from_yours": from_yours,
                    "moved_again": None,
                    "moved_since": None,
                    "unsent": unsent_of(ref_id) if ref_kind == "question" and part_of_making else None,
                },
            )
            entry["seq"] = row["seq"]
            entry.setdefault("rows", [])
            if row.get("moved_again"):
                entry |= {"moved_again": row["moved_again"], "moved_since": row.get("moved_since")}
            if not part_of_making:
                entry["rows"].append(row)
    newest = sorted(entries.values(), key=lambda e: e["seq"], reverse=True)
    for entry in newest:
        del entry["seq"]
        fields, entry["details"] = activity_lines.told(entry.pop("rows"), side_name)
        plain = [f for f in fields if f not in _HOW_KNOWN]
        entry["fields"] = plain if plain or entry["details"] else fields
    return activity_lines.once(newest)[:ACTIVITY_MAX]


def _bookkeeping(row: dict[str, Any], made_with: Any) -> bool:
    """Whether a ledger row is no news to the person: the app's own work on what it holds, or the person's own change
    that sets someone's organization to one made in the same change (they work for the business they just added)."""
    if activity_lines.upkeep(row["op"]):
        return True
    if row["version"] == 1 or row["actor"] != "pm" or not row.get("changeset") or row.get("field") != "org":
        return False
    after = row.get("after")
    pointed = {after} if isinstance(after, str) else set(after) if isinstance(after, list) else set()
    pointed = {p for p in pointed if isinstance(p, str)}
    return bool(pointed & made_with(row["changeset"]) - {row["record_id"]})


def open_count(view: Any, person_id: str, pm: str | None) -> int:
    """How many open things a person's page counts for them: what is open with them, as `_open_with` lists it. On the
    page of the person themselves only the actions count (their questions are a tab of their own), so the table and the
    page say one number."""
    actions, questions = _open_with(view, "person", person_id, pm)
    return len(actions) if person_id == pm else len(actions) + len(questions)


def open_counts(view: Any, pm: str | None, person_ids: Iterable[str]) -> dict[str, int]:
    """`open_count` for each of these people at once: one pass over the open actions and questions, in place of one
    pass for each person."""
    wanted = set(person_ids)
    found = dict.fromkeys(wanted, 0)
    for action in view.shared_valued("action", "status", ("open", "held")):
        d = action.data
        if d.get("status") not in ("open", "held"):
            continue
        reached = {o.get("person") for o in d.get("owners") or []}
        if pm and pm in reached:
            # What the person promised someone, or a reply someone asked for, is open with that someone too.
            reached = reached | set(d.get("promised_to") or []) | {d.get("asker")}
        for pid in reached & wanted:
            found[pid] += 1
    for question in view.shared_valued("question", "status", ("open", "sent")):
        d = question.data
        # The person's own page counts only their actions (their questions are a tab of their own).
        if d.get("status") in ("open", "sent") and d.get("to") in wanted and d.get("to") != pm:
            found[d["to"]] += 1
    return found


def counts(view: Any, here: Any = None) -> dict[str, dict[str, Any]]:
    """For the tables: per person, open items with them and when they were last contacted; per project, open
    actions, open questions and when it last changed."""
    people: dict[str, dict[str, Any]] = {}
    projects: dict[str, dict[str, Any]] = {}

    def person(pid: str) -> dict[str, Any]:
        return people.setdefault(pid, {"open_items": 0, "last_contact": None})

    def project(pid: str) -> dict[str, Any]:
        return projects.setdefault(pid, {"open_actions": 0, "open_questions": 0, "last_change": None})

    for a in view.shared_valued("action", "status", ("open", "held")):
        d = a.data
        if d.get("status") not in ("open", "held"):
            continue
        for owner in d.get("owners") or []:
            entry = person(owner["person"])
            entry["open_items"] += 1
            told = (d.get("told") or {}).get(owner["person"])
            if told and (entry["last_contact"] is None or str(told) > entry["last_contact"]):
                entry["last_contact"] = str(told)
        if d.get("project"):
            project(d["project"])["open_actions"] += 1
    for q in view.shared_list("question"):
        d = q.data
        if d.get("status") in ("open", "sent") and d.get("to"):
            person(d["to"])["open_items"] += 1
            if (d.get("resolves") or {}).get("kind") not in ROUTING:
                for pid in d.get("projects") or []:
                    project(pid)["open_questions"] += 1
        if d.get("sent_at") and d.get("to"):
            entry = person(d["to"])
            sent = day_text(d["sent_at"], here or UTC)
            if entry["last_contact"] is None or sent > entry["last_contact"]:
                entry["last_contact"] = sent
    for row in view.ledger(kind="project"):
        entry = project(row["record_id"])
        if entry["last_change"] is None or str(row["at"]) > entry["last_change"]:
            entry["last_change"] = str(row["at"])
    return {"people": people, "projects": projects}
