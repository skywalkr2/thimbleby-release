"""What others read never names the assistant (design 6.7, 6.12).

The assistant is never a source, a reporter or an author on anything another person reads: a shared page, a history
line, an update, a message. The names it is blocked by are the one the person gave it now, every name they gave it
before (kept in the settings history) and the product's default, matched as whole words and ignoring case. Four
guards use them:

- `op_problem`: the applier refuses an op that writes what others read when it holds one of the names;
- `SourceLabels`: a history row shown to a reader says where the change came from (the input and its day, or the
  person for their own words), never who made it;
- `outgoing_problem` and `check_outgoing`: what goes out (a message to copy, a draft for someone else) is refused
  while it still holds a name where it attributes something (a bare mention is a warning, `outgoing_mention`, shown
  on the draft), and the reason says where;
- `sweep`: lines written before the guard, or before a rename, are re-sourced from the ledger's evidence with their
  dates kept, as one change of the core's own with Undo;
- `sweep_ids`: op labels written before a screen could name a record by its title are re-made from the record; record
  titles, which may be the person's own words, are never touched.

The person's own screens may still say the assistant did something; nothing here touches the ledger's own rows.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import UTC, date
from typing import Any

from engine import id_words
from engine.config.schema import LanguageFile, MessageSettings, WorkspaceFile
from engine.language_words import language_words
from engine.local_day import day_of
from engine.names import People
from engine.review_batches import applied_payload
from engine.storage import StoreError, WriteContext
from engine.titles import title_for
from engine.written_dates import day_words

#: The setting that holds the assistant's name, and the key its history is kept under.
NAME_KEY = "workspace.assistant_name"
DEFAULT_NAME = WorkspaceFile.model_fields["assistant_name"].default
#: The plain word an earlier default name was, and what the assistant is called when it has no name of its own.
GENERIC_DEFAULT = "Assistant"
#: What a changeset made by the sweep is recorded as (`Changeset.by_rule`).
RULE = "history_resourced"

#: The text each op writes that others read, by op.
READ_BY_OTHERS_OPS: dict[str, tuple[str, ...]] = {
    "note": ("text",),
    "fact": ("text",),
    "event.add": ("title",),
    "series.add": ("title",),
    "record.log": ("text",),
    "action.add": ("text", "waiting_for", "reply"),
    "action.reply": ("text",),
    "action.hold": ("waiting_for",),
    "action.drop": ("reason",),
    "action.part": ("delivered", "left"),
    "action.news": ("text",),
    "question.add": ("title", "text"),
    "question.update": ("title", "text"),
    "question.drop": ("reason",),
    "question.done": ("answer",),
    "project.add": ("name", "summary"),
}
#: The fields `record.set` writes that others read, by kind of record.
READ_BY_OTHERS_FIELDS: dict[str, frozenset[str]] = {
    "project": frozenset({"summary"}),
    "action": frozenset({"text", "notes"}),
    "question": frozenset({"title", "text"}),
}
#: Fields of any op that name who a thing came from; they are checked on every op.
SOURCE_FIELDS = ("said_by", "reported_by", "author", "reporter")


def assistant_names(view: Any, current: str) -> list[str]:
    """Every name the assistant has gone by: the current one first, then each earlier or later value the settings
    history holds, then the product's default. Each once, in order."""
    found: list[Any] = [current]
    for stored in view.list("setting_change"):
        if stored.data.get("key") == NAME_KEY:
            found += [stored.data.get("before"), stored.data.get("after")]
    found += [DEFAULT_NAME, GENERIC_DEFAULT]
    names: list[str] = []
    seen: set[str] = set()
    for name in found:
        text = " ".join(name.split()) if isinstance(name, str) else ""
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            names.append(text)
    return names


def not_people(view: Any, names: list[str], also: Iterable[str] = ()) -> list[str]:
    """The names that belong to no one in People: a name the person gave the assistant that is also the name of someone
    they deal with (a colleague called Reginald) is that person's when it is written in a record, whatever the
    assistant is called. Matched, ignoring case, against each person's full name, its first word and their other
    names. `also` adds names to treat as someone's, such as a message's recipients."""
    known: set[str] = {" ".join(str(n).split()).casefold() for n in also if str(n).strip()}
    for person in view.list("person"):
        full = " ".join(str(person.data.get("full_name") or "").split())
        if full:
            known.add(full.casefold())
            known.add(full.split()[0].casefold())
        if person.data.get("first_name"):
            known.add(" ".join(str(person.data["first_name"]).split()).casefold())
        known.update(" ".join(str(a).split()).casefold() for a in person.data.get("aliases") or [] if a)
    return [n for n in names if n.casefold() not in known]


#: Names that are also ordinary words ("an executive assistant"): in free text they count only where they attribute
#: something, never as a word in a sentence, nor where it is somebody's job or title (`_is_someones`).
GENERIC_NAMES = frozenset({"assistant", "the assistant", "your assistant"})
#: Where a generic name attributes: after "by", "from" or "per", or before a date, "'s" or "judgment".
_BEFORE = (
    r"(?:\b(?:by|from|per|reported by|source:?|according to|drafted (?:with|using)|written with|generated with"
    r"|thanks to|courtesy of|credit to|credits? goes to|kudos to|props to|shout-?out to|hat tip to|with help from"
    r"|with thanks to|(?:written|drafted|prepared|compiled|produced|put together|worked out|co-?written|co-?authored)"
    r"\s+(?:together\s+)?with)\s+)"
)
_AFTER = (
    r"(?=(?:'s|\u2019s)?\s*(?:,\s*\d|\d{1,2}/\d{1,2}|(?:pm\s+)?judge?ment\b"
    r"|(?:analysis|view|assessment|take|opinion|recommendation|advice|reading|estimate|forecast|summary)\b"
    r"|(?:says|said|thinks|believes|recommends|suggests|notes|wrote|found|flagged|estimates)\b"
    r"|(?:noted|suggested|recommended|pointed out|reports|reported|estimated|put it|explained|confirmed|advised)\b))"
)


#: Where a name stands as the subject of a clause: at the start of the text or of a sentence, after a comma or after a
#: word that opens a clause, and followed (after an optional "and I") by a lowercase word that is not a preposition,
#: article, conjunction, pronoun or a form of "be" or a modal (so "<name> drafted this" credits, "Ask <name> about
#: it" and "Can we meet, <name>?" do not).
_CLAUSE_START = (
    r"(?:(?:^|[.!?;:\n,]|\b(?:that|as|and|but|because|so|when|if|while|since|which|who|then|though|although))\s*)"
)
_NOT_A_VERB = (
    r"(?:a|an|the|to|from|about|for|on|in|at|of|with|by|and|or|but|as|if|so|than|then|that|this|these|those|is|are|was"
    r"|were|am|be|been|will|would|can|could|should|may|might|must|shall|who|whom|whose|which|where|when|while|because"
    r"|since|into|onto|over|under|after|before|until|via|per|my|your|our|his|her|their|its|me|us|him|them|you|it"
    r"|there|here|has|have|had)"
)
_SUBJECT_AFTER = (
    r"(?=(?:\s+(?:and|&)\s+(?:I|we|me|us|the team))?\s+(?:(?:has|have|had)\s+(?:\w+ly\s+)?\w+(?:ed|ten|ne|ught|und)\b"
    r"|(?!" + _NOT_A_VERB + r"\b)(?-i:[a-z])))"
)
#: A possessive that credits work: "<name>'s draft", "<name>'s latest notes".
_WORK_NOUNS = (
    r"(?:draft|drafts|notes?|version|wording|text|message|email|reply|report|plan|write-?up|suggestions?|proposal"
    r"|summary|timeline|minutes|answer|findings?)"
)
_POSSESSIVE_AFTER = r"(?=(?:'s|\u2019s)\s+(?:[a-z-]+\s+)?" + _WORK_NOUNS + r"\b)"


def _pattern(names: Iterable[str], attribution_only: bool = False) -> re.Pattern[str] | None:
    """The pattern the names are found by. A name the person gave counts anywhere as a whole word; an ordinary word
    ("assistant") only where it attributes something. With `attribution_only`, every name counts only where it
    attributes something (what goes to another person: a bare mention is a warning there, not a refusal)."""
    words = sorted({n for n in names if n}, key=len, reverse=True)
    if not words:
        return None
    specific = [re.escape(w) for w in words if attribution_only is False and w.casefold() not in GENERIC_NAMES]
    generic = [re.escape(w) for w in words if attribution_only or w.casefold() in GENERIC_NAMES]
    parts = []
    if specific:
        parts.append(r"(?<!\w)(?P<s>" + "|".join(specific) + r")(?!\w)")
    if generic:
        alternatives = "|".join(generic)
        parts.append(_BEFORE + r"(?P<g1>" + alternatives + r")(?!\w)")
        parts.append(r"(?<!\w)(?P<g2>" + alternatives + r")" + _AFTER)
        if attribution_only:
            parts.append(_CLAUSE_START + r"(?P<g3>" + alternatives + r")(?!\w)" + _SUBJECT_AFTER)
            parts.append(r"(?<!\w)(?P<g4>" + alternatives + r")" + _POSSESSIVE_AFTER)
    return re.compile("|".join(parts), re.IGNORECASE | re.MULTILINE)


_GROUPS = ("s", "g1", "g2", "g3", "g4")
#: What may stand right before an ordinary word that is still the app: a word that opens a clause, or an article.
_APP_BEFORE = frozenset(
    [
        "that",
        "as",
        "and",
        "but",
        "because",
        "so",
        "when",
        "if",
        "while",
        "since",
        "which",
        "who",
        "then",
        "though",
        "although",
        "the",
        "your",
        "ai",
    ]
)
_WORD_BEFORE = re.compile(r"([\w'\u2019-]+)[ \t]+$")
#: A dated or judged attribution is the app's whatever stands before it, unless that says whose assistant it is.
_DATED = re.compile(r"(?:'s|\u2019s)?\s*(?:,\s*\d|\d{1,2}/\d{1,2}|(?:pm\s+)?judge?ment\b)", re.IGNORECASE)
_WHOSE = re.compile(r"(?:my|our|his|her|their|\w+(?:'s|\u2019s))", re.IGNORECASE)
#: The rest of a job or a title: a name or a word of the title right after ("Assistant Dean Lopez", "assistant
#: manager"), never a word that only joins what follows.
_TITLE_AFTER = re.compile(
    r"[ \t]+(?!(?:" + _NOT_A_VERB + r"|i|we|they|he|she|today|yesterday)\b)[^\W\d_]", re.IGNORECASE
)
#: What an ordinary word does as the subject of a clause: a verb of the past, not the rest of a job's name.
_DID = re.compile(
    r"(?:\s+(?:and|&)\s+(?:I|we|me|us|the team))?\s+(?:(?:has|have|had)\s+)?(?:\w+ly\s+)?"
    r"(?:\w+ed|wrote|written|made|put|found|built|did|done|sent|gave|told|thought|chose|took|says?|thinks?|helps?)\b",
    re.IGNORECASE,
)
#: What a person in that job does as much as the app: passing on what they said.
_PASSED_ON = re.compile(
    r"\s+(?:says|said|notes|noted|reports|reported|confirmed|explained|advised|pointed out|put it)\b", re.IGNORECASE
)


def _is_someones(text: str, group: str, start: int, end: int, outgoing: bool) -> bool:
    """Whether an ordinary word ("assistant") that seems to attribute something is a person: somebody's own assistant
    ("my assistant said"), a job or a title ("the dental assistant", "Assistant Dean Lopez") and, in what the person
    sends, the assistant of a place passing something on ("the assistant said she would call")."""
    after = text[end:]
    if group == "g1":
        return _TITLE_AFTER.match(after) is not None
    found = _WORD_BEFORE.search(text[max(0, start - 60) : start])
    before = found.group(1) if found is not None else None
    if _DATED.match(after):
        return before is not None and _WHOSE.fullmatch(before) is not None
    if before is not None and before.casefold() not in _APP_BEFORE:
        return True
    if group == "g3" and _DID.match(after) is None:
        return True
    return outgoing and before is not None and before.casefold() in ("the", "your") and bool(_PASSED_ON.match(after))


def _counts(text: str, found: re.Match[str], outgoing: bool) -> bool:
    """Whether a place the pattern found names the assistant, and not a person in that job."""
    group = next(k for k in _GROUPS if k in found.groupdict() and found.group(k))
    if group == "s" or found.group(group).casefold() not in GENERIC_NAMES:
        return True
    return not _is_someones(text, group, found.start(group), found.end(group), outgoing)


def _matched(found: re.Match[str]) -> str:
    return next(found.group(k) for k in _GROUPS if k in found.groupdict() and found.group(k))


def name_in(text: str, names: Iterable[str], attribution_only: bool = False) -> str | None:
    """The first of the names that `text` holds, as the name is written in `names`: a name the person gave anywhere as
    a whole word, and an ordinary word ("assistant") only where it attributes something (with `attribution_only`,
    every name only where it attributes something). Case is ignored."""
    names = list(names)
    pattern = _pattern(names, attribution_only)
    if pattern is None or not isinstance(text, str):
        return None
    found = next((m for m in pattern.finditer(text) if _counts(text, m, attribution_only)), None)
    if found is None:
        return None
    word = _matched(found)
    return next((n for n in names if n.casefold() == word.casefold()), word)


def names_in(value: Any, names: Iterable[str], attribution_only: bool = False) -> str | None:
    """The first of the names that any text inside `value` (a string, or lists and maps of them) holds."""
    names = list(names)
    if isinstance(value, str):
        return name_in(value, names, attribution_only)
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return next((found for item in value if (found := names_in(item, names, attribution_only))), None)
    return None


def op_problem(op: Any, names: Iterable[str]) -> str | None:
    """Why an op may not be applied: it writes what others read (the text of a shared item, a history line, a
    reporter or an author) and holds one of the names. None when it is clean."""
    names = list(names)
    data = op.model_dump(mode="json")
    where: list[tuple[str, Any]] = [(key, data.get(key)) for key in SOURCE_FIELDS]
    where += [(key, data.get(key)) for key in READ_BY_OTHERS_OPS.get(data["op"], ())]
    if data["op"] == "record.set" and data.get("field") in READ_BY_OTHERS_FIELDS.get(data.get("kind"), frozenset()):
        where.append((data["field"], data.get("value")))
    for key, value in where:
        found = names_in(value, names)
        if found is not None:
            return (
                f"{data['op']} writes {key}, which others read, and it names the assistant ({found}); the assistant "
                "is never a source, reporter or author there: cite where the change came from instead (the page, "
                "mail or person, and the day), or leave the name out"
            )
    return None


def name_warnings(view: Any, cfg: Any, changes: Iterable[Mapping[str, Any]]) -> list[str]:
    """What the person is told when they save settings that name the assistant after someone in People: crediting that
    name in a message is then taken to be the person, so a message that really credits the assistant would go out. One
    line per such change, in the wording sheet's words."""
    found: list[str] = []
    for change in changes:
        if change.get("key") != NAME_KEY or not isinstance(change.get("after"), str):
            continue
        name = " ".join(change["after"].split())
        if name and len(not_people(view, [name])) == 0:
            found.append(cfg.language.messages.assistant_named_like_person.format(name=name))
    return found


def crediting_name(view: Any, cfg: Any, text: str, recipients: Iterable[str] = ()) -> str | None:
    """The name of the assistant that `text` credits (a crediting phrase: "<name> says", "according to <name>",
    "<name>'s analysis", "drafted with or by <name>", a source or a dated attribution), or None. A name that is also
    someone in People, or one of the recipients, is that person's and never credits the assistant."""
    names = not_people(view, assistant_names(view, cfg.workspace.assistant_name), also=recipients)
    return name_in(text or "", names, attribution_only=True)


def outgoing_problem(view: Any, cfg: Any, parts: Mapping[str, str], recipients: Iterable[str] = ()) -> str | None:
    """Why content going to someone else is not offered: `parts` maps where each piece sits (a label a person
    understands) to its text, and the first that credits the assistant is the reason, in the wording sheet's words.
    The send waits for the person to reword it, or to say the name is a person (which adds them to People)."""
    recipients = list(recipients)
    for where, text in parts.items():
        found = crediting_name(view, cfg, text, recipients)
        if found is not None:
            return cfg.language.messages.withheld_name.format(where=where, name=found)
    return None


def outgoing_mention(view: Any, cfg: Any, parts: Mapping[str, str]) -> str | None:
    """A warning for content going to someone else that mentions a name the person gave the assistant without
    attributing anything to it (a colleague may share the name): shown on the draft, and the content can still be sent.
    An ordinary word ("assistant") never warns. None when there is nothing to say."""
    names = [n for n in assistant_names(view, cfg.workspace.assistant_name) if n.casefold() not in GENERIC_NAMES]
    for where, text in parts.items():
        found = name_in(text or "", names)
        if found is not None:
            return cfg.language.messages.mentioned_name.format(where=where, name=found)
    return None


def check_outgoing(view: Any, cfg: Any, parts: Mapping[str, str], recipients: Iterable[str] = ()) -> None:
    """Refuse content going to someone else that still credits the assistant, saying where."""
    problem = outgoing_problem(view, cfg, parts, recipients)
    if problem is not None:
        raise StoreError(problem)


def _day(value: Any) -> date | None:
    try:
        return day_of(value, UTC)
    except ValueError:
        return None


class SourceLabels:
    """What a history row says its source is, for readers: the evidence behind the change, never the assistant. With
    the settings (`cfg`) the wording and the person's name come from them; without, from the defaults."""

    def __init__(self, view: Any, cfg: Any = None):
        language = cfg.language if cfg is not None else LanguageFile()
        self.view = view
        self.words: MessageSettings = language.messages
        self.skip = list(language_words(language, "title_skip"))
        self.min_words = language.title_min_words
        pm = cfg.workspace.user.person if cfg is not None else getattr(view, "user", None)
        self.people = People.from_records(
            {p.id: p.data for p in view.list("person")}, pm, self_words=language_words(language, "self_words")
        )
        self.names = assistant_names(view, cfg.workspace.assistant_name if cfg is not None else DEFAULT_NAME)

    def _on(self, day: date | None) -> str:
        return day_words(day, self.words.source_date_format) if day else ""

    def recorded(self, day: date | None) -> str:
        return self.words.source_recorded.format(date=self._on(day))

    def _person(self, person: str | None, day: date | None) -> str:
        name = self.people.name(person) if person else ""
        if not name or name_in(name, self.names):
            return self.recorded(day)
        return self.words.source_by_person.format(who=name, date=self._on(day))

    def __call__(self, row: Mapping[str, Any]) -> str:
        """The source of one ledger row: the input its evidence cites (else the one its request is about), cited by
        the one known person it came from, or by its title and day; the person's own words are the person's; a row
        with no evidence at all is "recorded" on its day."""
        view, pm = self.view, self.people.pm
        at = _day(row.get("at"))
        cited = (row.get("evidence") or {}).get("source")
        request = view.get("request", row["request"], include_deleted=True) if row.get("request") else None
        found = view.get("source", cited) if cited and cited != "note" else None
        if found is None and cited != "note" and request is not None and request.data.get("source"):
            found = view.get("source", request.data["source"])
        if found is None:
            own = cited == "note" or (request is not None and request.data.get("origin") == "pm")
            if own or (row.get("actor") == "pm" and request is None):
                return self._person(pm, at)
            return self.recorded(at)
        data = found.data
        day = _day(data.get("received_at")) or at
        if (data.get("watched") or {}).get("by_you"):
            return self._person(pm, day)  # their own work in a watched source, such as mail they sent
        if data.get("trust") == "trusted":
            return self._person(data.get("author") or pm, day)
        title = title_for(
            request.data if request is not None else {},
            data,
            None,
            people=self.people,
            skip=self.skip,
            min_words=self.min_words,
        )
        if title.person:
            return self._person(title.person, day)
        what = title.topic or " ".join(str(data.get("title") or "").split())
        if not what or name_in(what, self.names):
            return self.recorded(day)
        return self.words.source_input.format(date=self._on(day), what=what)


def reader_row(row: Mapping[str, Any], label: str) -> dict[str, Any]:
    """A ledger row as a reader is shown it: `actor` is the person (`pm`) or an input (`input`), never the assistant,
    and `source` says where the change came from."""
    return {**row, "actor": "pm" if row.get("actor") == "pm" else "input", "source": label}


def _line_row(view: Any, project: str, line: Mapping[str, Any]) -> dict[str, Any] | None:
    """The ledger row that added a history line to a project: the first whose log held the line afterwards and not
    before."""
    for row in view.ledger(kind="project", record_id=project):
        if row.get("field") != "log":
            continue
        if line in (row.get("after") or []) and line not in (row.get("before") or []):
            return row
    return None


def _resourced(text: str, names: list[str], label: str) -> str:
    """`text` with each attribution to the assistant replaced by `label`: a whole "<name>[ a few words], <date>" or
    "<name>'s judgment" phrase where there is one, else the name alone."""
    alternatives = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    phrase = re.compile(
        r"(?<!\w)(?:" + alternatives + r")(?:'s|\u2019s)?(?:\s+[A-Za-z]+){0,3}?\s*,\s*\d{1,2}/\d{1,2}(?:/\d{2,4})?"
        r"|(?<!\w)(?:" + alternatives + r")(?:'s|\u2019s)?\s+(?:pm\s+)?judge?ment\b",
        re.IGNORECASE,
    )
    text = phrase.sub(lambda _m: label, text)
    pattern = _pattern(names)
    if pattern is None:
        return text
    return pattern.sub(lambda m: label if _counts(text, m, False) else m.group(0), text)


def sweep(store: Any, cfg: Any) -> str | None:
    """Find history lines (a project's update log) that name the assistant and put the evidence in the name's place,
    from the ledger row that wrote each line, keeping its date. All in one change of the core's own, recorded in the
    ledger, that Undo takes back. Returns the changeset's id, or None when no line names the assistant."""
    from engine.applier import OpOutcome

    view = store.read()
    names = assistant_names(view, cfg.workspace.assistant_name)
    labels = SourceLabels(view, cfg)
    fixes: list[tuple[Any, list[dict[str, Any]]]] = []
    count = 0
    for project in view.list("project"):
        lines = [dict(entry) for entry in project.data.get("log") or []]
        changed = False
        for entry in lines:
            if name_in(entry["text"], names) is None:
                continue
            row = _line_row(view, project.id, entry)
            label = labels(row) if row is not None else labels.recorded(_day(entry["on"]))
            if name_in(label, names):
                label = labels.recorded(_day(entry["on"]))
            entry["text"] = _resourced(entry["text"], names, label)
            changed = True
            count += 1
        if changed:
            fixes.append((project, lines))
    if not fixes:
        return None
    with store.transaction() as tx:
        cs_id = tx.new_id("changeset")
        request = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "schedule",
                "state": "done",
                "created_at": store.clock(),
                "changeset": cs_id,
            },
            WriteContext("engine", "trusted", "outward.request"),
        )
        outcomes = []
        for index, (project, lines) in enumerate(fixes):
            w = WriteContext("engine", "trusted", f"outward.resource#{index}", cs_id, request.id)
            tx.update("project", project.id, {"log": lines}, w, read_version=project.version)
            outcomes.append(
                OpOutcome(
                    index,
                    {"op": "outward.resource", "project": project.id},
                    "applied",
                    f"op{index}",
                    records=[{"kind": "project", "id": project.id}],
                    label=cfg.language.messages.resourced_label,
                )
            )
        tx.create(
            "changeset",
            {
                "request": request.id,
                "summary": cfg.language.messages.resourced_summary.format(count=count),
                "ops": [asdict(o) for o in outcomes],
                "status": "applied",
                "trust": "trusted",
                "by_rule": RULE,
                "created_at": store.clock(),
            },
            WriteContext("engine", "trusted", "changeset.record"),
            record_id=cs_id,
        )
    store.plugins.publish("changeset.applied", applied_payload(store, cs_id), follows=cs_id)
    return cs_id


#: The engine's own part in re-wording what a person reads (it is no one's note and no assistant's work).
_REWORD = WriteContext("engine", "trusted", "outward.reword")


def _relabel(outcome: Mapping[str, Any], view: Any, store: Any, by_prefix: Mapping[str, str], given: set[str]) -> str:
    """An op's label as it is made now (by title), from the op the changeset kept; where the op can't be read again,
    the old label with each id replaced by the record's name. Words in `given` (ones the op's own evidence quotes)
    are the input's, never taken for ids."""
    from engine.applier import _label

    label = str(outcome["label"])
    model = store.plugins.ops.get((outcome.get("op") or {}).get("op", ""))
    try:
        fresh = _label(model.model_validate(outcome["op"]), view, store) if model is not None else None
    except Exception:
        fresh = None
    if fresh and not id_words.ids_in(fresh, view, by_prefix, skip=given):
        return fresh
    return id_words.reword(label, view, by_prefix, skip=given)


def _made_by_person(view: Any, changeset: Any) -> bool:
    """Whether the person made a change themselves, on a screen, with no AI run: its labels are their own words."""
    if changeset.data.get("run") or changeset.data.get("trust") != "trusted":
        return False
    request = view.get("request", changeset.data.get("request") or "")
    return request is not None and request.data.get("origin") == "pm"


def sweep_ids(store: Any, cfg: Any) -> int:
    """Re-make each stored op label that holds the id of a record as labels are made now, naming the record by its
    title. A label is the app's own words, so this changes nothing anyone wrote: record titles are never touched, since
    a title the person typed is theirs, and the invariant keeps the assistant from writing an id into one. The labels
    of the person's own changes are left as they are, and so is a word the op's own evidence quotes (an outside
    tracker's key, such as Q-3) and any id of a change, request, run or saved input. Returns how many changes had a
    label re-made; 0 when none holds an id."""
    view = store.read()
    by_prefix = id_words.prefixes(store.plugins.records)
    label_fixes: list[tuple[Any, list[dict[str, Any]]]] = []
    for changeset in view.list("changeset"):
        ops = [dict(o) for o in changeset.data.get("ops") or []]
        changed = False
        for outcome in ops:
            label = outcome.get("label")
            given = id_words.given_ids(*id_words.quotes_in(outcome.get("op") or {}))
            if label and id_words.ids_in(label, view, by_prefix, skip=given):
                if _made_by_person(view, changeset):
                    break
                fresh = _relabel(outcome, view, store, by_prefix, given)
                if fresh != label:
                    outcome["label"] = fresh
                    changed = True
        if changed:
            label_fixes.append((changeset, ops))
    if not label_fixes:
        return 0
    with store.transaction() as tx:
        for changeset, ops in label_fixes:
            tx.update("changeset", changeset.id, {"ops": ops}, _REWORD, read_version=changeset.version)
    return len(label_fixes)
