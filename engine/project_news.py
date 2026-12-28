"""News about where a project stands (design 6.7): its summary, its status, its stage and the day it is for.

The person's own typed note about one project it names changes that project at once, with Undo. The same news from
anywhere else (a mail, a paste, a file, a mail of theirs sent back to be read again) is suggested for the project as one
question, and nothing on it changes before the answer. Nothing but the person's own act closes or pauses a project that
still has open work: that is asked, and the question names what is left.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from engine import lists
from engine.language_words import language_words
from engine.ops import RecordSetOp
from engine.sides import side_ids, word

#: The fields that say where a project stands.
FIELDS = ("summary", "status", "phase", "target")
#: The check that holds a change to one of them.
CHECK = "project-news"
#: How many open items a question about closing a project names before it counts the rest.
NAMED = 3
_STILL_OPEN = {"action": ("open", "held"), "question": ("open", "sent")}


def about(view: Any, cfg: Any, op: Any) -> str | None:
    """The project whose standing an op would change, or None. A side is a group of projects, never one itself."""
    if not (isinstance(op, RecordSetOp) and op.kind == "project" and op.field in FIELDS):
        return None
    return op.id if view.get("project", op.id) is not None and op.id not in side_ids(view, cfg) else None


def stops(view: Any, op: RecordSetOp) -> bool:
    """Whether an op closes or pauses a project that is neither now: a status whose meaning is done or blocked, or a
    stage whose words mean the end."""
    now = view.get("project", op.id).data.get(op.field)
    if not op.value or op.value == now:
        return False
    if op.field == "status":
        meaning = lists.describe(view, "project-status", op.value).meaning
        return meaning in ("done", "blocked") and meaning != lists.describe(view, "project-status", now).meaning
    return op.field == "phase" and lists.suggest(str(op.value))["meaning"] == "done"


def open_work(view: Any, project: str, ended: Collection[tuple[str, str]] = ()) -> list[str]:
    """What is still open on a project and on the projects inside it, in its own words: the to-dos, then the questions.
    `ended` is what the same change ends, by kind and id."""
    inside = _with_inside(view, project)
    found = []
    for kind, words in (("action", "text"), ("question", "title")):
        for record in view.list(kind):
            on = record.data.get("projects") or [] if kind == "question" else [record.data.get("project")]
            if (
                record.data.get("status") in _STILL_OPEN[kind]
                and inside & set(on)
                and (kind, record.id) not in ended
                and (said := " ".join(str(record.data.get(words) or "").split()))
            ):
                found.append(said)
    return found


def _with_inside(view: Any, project: str) -> set[str]:
    """A project and every project inside it."""
    under: dict[str, list[str]] = {}
    for p in view.list("project"):
        if p.data.get("parent"):
            under.setdefault(p.data["parent"], []).append(p.id)
    found: set[str] = set()
    look = [project]
    while look:
        if (each := look.pop()) not in found:
            found.add(each)
            look += under.get(each, [])
    return found


def names_only(view: Any, cfg: Any, typed: str, project: str, *, given: bool = False) -> bool:
    """Whether what the person typed is about this one project: it names it and no other, the projects it is inside
    aside. A name that stands only inside a longer project's name isn't named by it. `given` is for a note typed on the
    project itself, which need not name it."""
    from engine.knowledge_section import projects_named_in
    from engine.projects import chain

    named = set(projects_named_in(view, typed, cfg)) - set(side_ids(view, cfg))
    for each in list(named):
        longer = [n for other in named - {each} for n in _names(view, other) if any(m in n for m in _names(view, each))]
        if longer:
            rest = typed
            for name in longer:
                rest = re.sub(re.escape(name), " ", rest, flags=re.IGNORECASE)
            if each not in projects_named_in(view, rest, cfg):
                named.discard(each)
    if project not in named and not given:
        return False
    return named <= {p.id for p in chain(view, project)}


def without_summary(view: Any, cfg: Any, typed: str) -> Any | None:
    """The one project the person's note is about, when nobody has summed it up yet; None otherwise."""
    from engine.knowledge_section import projects_named_in

    for project in projects_named_in(view, typed, cfg):
        stored = view.get("project", project)
        if not str(stored.data.get("summary") or "").strip() and names_only(view, cfg, typed, project):
            return stored
    return None


def _names(view: Any, project: str) -> list[str]:
    data = view.get("project", project).data
    return [n.casefold() for n in (data.get("name"), *(data.get("aliases") or [])) if n and n.strip()]


def says_it_ended(view: Any, cfg: Any, text: str, project: str) -> bool:
    """Whether a text says that the project itself is over, not a step or a part of it: "Lantern Walk is over" and "We
    wrapped up the Lantern Walk" do, "The posters for Lantern Walk are done" and "We finished the Lantern Walk booklet"
    don't. A text that says it another way is asked about."""
    leads = {w.casefold() for w in language_words(cfg.language, "project_name_leads") or []}
    small = leads | {w.casefold() for w in language_words(cfg.language, "quote_skip_words") or []}
    ended = [_words(p) for p in language_words(cfg.language, "project_over_words") or []]
    ended.sort(key=len, reverse=True)
    for part in _PARTS.split(text):
        words = _words(part)
        for name in map(_words, _names(view, project)):
            for at in range(len(words) - len(name) + 1):
                if words[at : at + len(name)] != name:
                    continue
                before, after = words[:at], words[at + len(name) :]
                while before and before[-1] in leads:
                    before.pop()
                if not before and _first_said(after, ended, small):
                    return True
                if (not after or after[0] in small) and any(before[-len(p) :] == p for p in ended if p):
                    return True
    return False


#: Where one statement ends and the next begins.
_PARTS = re.compile(r"[.!?;:,\n]+")


def _words(text: str) -> list[str]:
    return re.findall(r"[\w'-]+", text.casefold().replace("\u2019", "'"))


def _first_said(words: list[str], phrases: list[list[str]], small: set[str]) -> bool:
    """Whether one of the phrases comes after nothing but small words, and nothing hangs on it but small words."""
    for at in range(len(words)):
        if any(p and words[at : at + len(p)] == p for p in phrases):
            return True
        if words[at] not in small:
            return False
    return False


def suggested(view: Any, cfg: Any, project: str) -> str:
    """Why news that isn't the person's own typed words waits."""
    return _said(view, cfg, "held.project.suggested", project)


def unclear(view: Any, cfg: Any, project: str) -> str:
    """Why the person's own note waits when it isn't about this one project alone, or gives no such day."""
    return _said(view, cfg, "held.project.unclear", project)


def left(view: Any, cfg: Any, project: str, items: list[str]) -> str:
    """Why closing or pausing a project waits: what is still open on it, by name."""
    shown = "; ".join(f"“{item}”" for item in items[:NAMED])
    more = len(items) - NAMED
    if more > 0:
        shown = word(cfg, "held.project.more").format(items=shown, n=more)
    return _said(view, cfg, "held.project.left", project).format(items=shown)


def _said(view: Any, cfg: Any, key: str, project: str) -> str:
    name = str(view.get("project", project).data.get("name") or project)
    return word(cfg, key).replace("{project}", name.replace("{", "(").replace("}", ")"))


def together(outcomes: list[Any], comes_in_with: str) -> None:
    """Make the news of one input about one project one question: of the steps that wait for that reason alone, the
    first asks (an ending that waits in the same change asks for all of it), and the others come in with its yes and go
    with its no."""
    from engine.endings import PROJECT_ENDING_CHECK

    waiting: dict[str, list[Any]] = {}
    for each in outcomes:
        if each.status != "held" or each.waits_for is not None or each.question:
            continue
        held = {p.get("check") for p in each.problems if p.get("severity") == "hold"}
        ends = held == {PROJECT_ENDING_CHECK} and each.op.get("op") == "record.set"
        if held == {CHECK} or ends:
            waiting.setdefault(str(each.op.get("id")), []).append((not ends, each.index, each))
    for steps in waiting.values():
        (_, _, first), *rest = sorted(steps, key=lambda s: s[:2])
        for _, _, each in rest:
            each.waits_for = first.index
            each.reason = comes_in_with.format(first.label or first.op["op"])


def with_it(outcome: Mapping[str, Any], outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The other news of the same project that comes in with this step's yes, while it still waits."""
    return [
        o
        for o in outcomes
        if o.get("status") == "held"
        and o.get("waits_for") == outcome.get("index")
        and any(p.get("check") == CHECK for p in o.get("problems") or [])
    ]
