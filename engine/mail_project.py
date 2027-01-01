"""The one project of the person's a mail message is about, and where what comes of it goes (design 6.18, 6.32).

A person who runs a business of their own writes about it from any of their mailboxes. What comes of a message that
names one of their projects may belong with that project, though the message was read from a mailbox of another side.
That is a step between sides, so the person takes it: the item stays with its mailbox and carries the project as a
suggestion, and one press moves it there. An item that is already on the project's own side crosses nothing, so it is
filed with the project. Which project is decided by rule, never by the assistant's answer:

- **The name** counts only in the writer's own words or the subject: never in quoted or forwarded text, a signature or
  an attached file. An alias counts, and so does a name, or a part of a name of two words or more, that says enough by
  itself. A name that is also a person's says nothing. Two projects, a project that ended, or the name of another side
  beside it: none.
- **The sides** are Personal and the person's own businesses alone. A job never gives or gets anything this way.
- **The person's word stands**: a sender's rule, and what they moved off that side before in the same conversation or
  from the same sender.

A new to-do, question or fact carries the suggestion. The message, the notes taken from it and all else it says stay
with its mailbox's side."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from engine import filing, reply_lines, sides, whose
from engine.names import entry_parts
from engine.ops import ActionAddOp, FactOp, ProjectAddOp, QuestionAddOp
from engine.records import FiledBy
from engine.storage.store import id_number

_FILED = (ActionAddOp, QuestionAddOp, FactOp)

#: Where the text of a message ends and what its files gave begins (`engine/extract/attached.py`).
_FILES_BEGIN = re.compile(r"^(?:Attached file: |Not kept as a file: )", re.MULTILINE)
#: Something with an address in it, as far as a heading over quoted words needs: letters on both sides of the sign.
_ADDRESS = re.compile(r"[^\s@<]@[^\s@>]")


@dataclass(frozen=True)
class About:
    """The project a message is about, the side it is on, the words that named it, and whether the mailbox the
    message was read from serves that side."""

    project: str
    side: str
    word: str
    own: bool


def own_words(raw_input: str | None) -> str:
    """The subject of a message and what its writer wrote themselves: nothing quoted, forwarded, signed or attached."""
    from engine.reply_split import split_message

    head = reply_lines.leading_headers(raw_input or "")
    if head is None:
        return ""
    body = _FILES_BEGIN.split(head[1], maxsplit=1)[0]
    return f"{head[0].get('subject', '')}\n{_above_history(split_message(body).new)}"


def _above_history(text: str) -> str:
    """A text up to where somebody else's words may begin under a heading `reply_split` isn't sure of: a line that holds
    an address and ends in a colon, in any language, or the From line of a header with another of its fields under it.
    Each line is looked at once, so a line of any length takes time in line with its length."""
    from engine.reply_split import header_field, opens_from

    lines = text.split("\n")
    for i, line in enumerate(lines):
        said = line.strip()
        heading = said.endswith(":") and _ADDRESS.search(said, 0, len(said) - 1)
        if heading or ("@" in said and opens_from(said) and i + 1 < len(lines) and header_field(lines[i + 1])):
            return "\n".join(lines[:i])
    return text


def _peoples_names(people: Any) -> set[str]:
    """Every name a person on file goes by, whole and by its words."""
    found: set[str] = set()
    for data in people.records.values():
        for name in (data.get("full_name"), *(data.get("aliases") or [])):
            words = str(name or "").casefold().split()
            found |= {" ".join(words), *words}
    return found


def _all_named(
    view: Any, cfg: Any, people: Any, text: str, *, enough: Callable[[str, frozenset[str]], bool]
) -> tuple[dict[str, tuple[str, str]], set[str]]:
    """The projects a text names, each with its side and the words that named it; and the sides it names. `enough` is
    whether a name says by itself which project is meant."""
    everyday, taken = sides._everyday(cfg), _peoples_names(people)
    tops = set(sides.side_ids(view, cfg))
    personal = sides.personal_project(view, cfg)
    hits: list[tuple[str, str, list[re.Match[str]]]] = []
    for project in view.list("project"):
        side = sides.side_of_project(view, cfg, project.id)
        if side is None or project.id == personal:
            continue
        name = " ".join(str(project.data.get("name") or "").split())
        parts = [" ".join(part.split()) for part in sides._NAME_PARTS.split(name)]
        called = [" ".join(str(a).split()) for a in project.data.get("aliases") or []]
        called += [name] if name and enough(name, everyday) else []
        called += [part for part in parts if len(part.split()) > 1 and enough(part, everyday)]
        for words in called:
            pattern = sides._phrase(words) if words.casefold() not in taken else None
            if pattern is not None and (here := list(pattern.finditer(text))):
                hits.append((project.id, side, here))
    found: dict[str, tuple[str, str]] = {}
    beside: set[str] = set()
    for project_id, side, here in hits:
        others = [m for other, _, theirs in hits if other != project_id for m in theirs]
        own = next((m for m in here if not any(_inside(m, other) for other in others)), None)
        if own is None:
            continue  # it stands only inside the longer name of another project
        if project_id in tops:
            beside.add(project_id)
        else:
            found.setdefault(project_id, (side, " ".join(own.group(0).split())))
    return found, beside


def _inside(shorter: re.Match[str], longer: re.Match[str]) -> bool:
    """Whether one name found in a text is only a part of a longer one found there."""
    within = longer.start() <= shorter.start() and shorter.end() <= longer.end()
    return within and longer.end() - longer.start() > shorter.end() - shorter.start()


def _says_enough(name: str, everyday: frozenset[str]) -> bool:
    """Whether a name, not an alias the person gave, says which project is meant in a message, where it moves work from
    one side to another: three words or more, or one that is neither an everyday word nor a word of a letter or two."""
    words = [w.casefold() for w in name.split()]
    return len(words) > 2 or any(len(w) > 2 and w not in everyday for w in words)


def named(view: Any, cfg: Any, people: Any, text: str) -> tuple[str, str, str] | None:
    """The one project a text names, its side and the words that named it; none when it names none, several, one that
    ended, or another side of the person's beside it."""
    from engine.endings import project_ended

    found, beside = _all_named(view, cfg, people, text, enough=_says_enough)
    if len(found) != 1:
        return None
    ((project_id, (side, word)),) = found.items()
    if beside - {side} or project_ended(view, project_id):
        return None
    return project_id, side, word


def letter_about(store: Any, cfg: Any, change: dict[str, Any]) -> str | None:
    """The words that name a project of the person's in a new message somebody wrote to them alone, so it is never set
    aside as sales; none for any other mail. The sender's name, the subject and what the writer wrote themselves count,
    never quoted, forwarded, signed or attached text. A mailing (sent to many, automatic, or from an address that sends
    by itself), a message whose sender was found forged, and one from a sender whose mail the person turned down are not
    letters. It gives nothing but a place in the list: it is read as any other mail from outside is. So a name counts
    here as it does in a note, two everyday words together among them."""
    from engine.endings import project_ended
    from engine.names import People
    from engine.offer_mail import turned_down_senders
    from engine.triage import addressed_to_one, sender_address

    message = change.get("message") or {}
    address = sender_address(change)
    if change.get("change") != "new" or not address or message.get("bulk") or message.get("automatic"):
        return None
    if message.get("sender_verified") is False or not addressed_to_one(change):
        return None
    if any(address.startswith(str(s).strip().lower()) for s in cfg.watch.automated_mail.senders if str(s).strip()):
        return None
    sender = entry_parts(str(message.get("sender") or change.get("author") or ""))[0]
    text = "\n".join([sender, str(change.get("title") or ""), own_words(change.get("now"))])
    view = store.read()
    found, _ = _all_named(view, cfg, People(store, cfg), text, enough=sides._name_counts)
    named_now = [word for project, (_, word) in found.items() if not project_ended(view, project)]
    if not named_now or address in turned_down_senders(view, cfg):
        return None
    return named_now[0]


def project_names(view: Any, cfg: Any, on: frozenset[str] | None, most: int = 40) -> list[str]:
    """The names of the person's projects under way, for sorting the mail of a mailbox that serves the sides `on`: those
    of these sides, and of the person's own life and businesses when all of these are among them. None for a mailbox no
    side places. The newest first, at most `most`."""
    from engine.endings import project_ended

    if not on:
        return []
    own = own_life(view, cfg)
    reach = own | on if on <= own else on
    tops = set(sides.side_ids(view, cfg))
    names = [
        " ".join(str(p.data.get("name") or "").split())[:80]
        for p in sorted(view.list("project"), key=lambda p: id_number(p.id) or 0, reverse=True)
        if p.id not in tops and sides.side_of_project(view, cfg, p.id) in reach and not project_ended(view, p.id)
    ]
    return [name for name in dict.fromkeys(names) if name][:most]


def own_life(view: Any, cfg: Any) -> set[str]:
    """Personal and the person's own businesses: the sides between which a message's work may be filed."""
    held = {s.project for s in sides.side_list(view, cfg) if s.kind == "business"}
    personal = sides.personal_project(view, cfg)
    return held | ({personal} if personal else set())


def about(view: Any, cfg: Any, people: Any, source_id: str | None, raw_input: str | None) -> About | None:
    """The project a watched message is about, when it may be suggested on what comes of it; none otherwise."""
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("source") or not whose._message(view, source.data) or whose.forged(view, source_id):
        return None
    open_sides = own_life(view, cfg)
    boxes = [sides.watch_source_sides(view, cfg, box) for box in (watched["source"], *(watched.get("also_in") or []))]
    if not boxes[0] or any(served not in open_sides for box in boxes for served in box):
        return None
    if (found := named(view, cfg, people, own_words(raw_input))) is None:
        return None
    project, side, word = found
    if side not in open_sides:
        return None
    ruled = whose.ruled(view, cfg, source_id)
    if ruled is not None and ruled[0] != side:
        return None
    if filing.moved_off(view, cfg, source, side):
        return None
    return About(project, side, word, side in boxes[0])


def without_known(ops: list[Any], view: Any, cfg: Any, source_id: str | None) -> list[Any]:
    """The ops without a new project the person already has, by its name or an alias, on another side of their own life:
    a message read for one side is never shown another side's projects, so its answer may propose one of them as new.
    What the answer put under it is filed as if it had named no project, and then offers the one there is (`place`),
    whatever else the message names.
    A project that ended, a name that is only everyday words, a job's mailbox and a job's project are left to the
    person's answer."""
    from engine.endings import project_ended

    if not any(isinstance(op, ProjectAddOp) for op in ops):
        return ops
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("source") or not whose._message(view, source.data):
        return ops
    open_sides = own_life(view, cfg)
    if not (served := sides.watch_source_sides(view, cfg, watched["source"])) or not set(served) <= open_sides:
        return ops
    everyday = sides._everyday(cfg)
    known: dict[str, set[str]] = {}
    for project in view.list("project"):
        if sides.side_of_project(view, cfg, project.id) not in open_sides or project_ended(view, project.id):
            continue
        name = str(project.data.get("name") or "")
        called = {_plain_name(alias) for alias in project.data.get("aliases") or []}
        called |= {_plain_name(name)} if _says_enough(name, everyday) else set()
        for one in called:
            known.setdefault(one, set()).add(project.id)
    dropped = {
        _plain_name(op.name)
        for op in ops
        if isinstance(op, ProjectAddOp) and not op.children and _plain_name(op.name) in known
    }
    if not dropped:
        return ops
    out: list[Any] = []
    for op in ops:
        if isinstance(op, ProjectAddOp) and not op.children and _plain_name(op.name) in dropped:
            continue
        under = getattr(op, "project", None)
        if (
            isinstance(under, str)
            and _plain_name(under) in dropped
            and not type(op).model_fields["project"].is_required()
        ):
            (meant, *others) = known[_plain_name(under)]
            op = op.model_copy(update={"project": None})
            op._meant_project = None if others else meant
        out.append(op)
    return out


def _plain_name(name: Any) -> str:
    return " ".join(str(name).split()).casefold()


def place(ops: list[Any], found: About | None, view: Any, cfg: Any, people: Any, sender: str | None) -> list[Any]:
    """The ops with each new to-do, question and fact the message gave under the project it is about (`found`), when the
    item is on that project's side and the message's mailbox serves it, or else carrying the project as a suggestion.
    One whose answer meant a project by its name (`without_known`) carries that one as a suggestion. One the
    assistant put under another project itself is left as it is, and so is one that names somebody who is on another
    side alone."""
    if any(isinstance(op, ProjectAddOp) for op in ops):
        return ops
    tops = set(sides.side_ids(view, cfg))
    out: list[Any] = []
    for op in ops:
        meant = op._meant_project
        project = meant or (found.project if found is not None else None)
        side = sides.side_of_project(view, cfg, meant) if meant else found.side if found is not None else None
        if (
            not isinstance(op, _FILED)
            or project is None
            or op.project not in tops
            or op.project == project
            or _someone_elsewhere(op, side, view, cfg, people, sender)
        ):
            out.append(op)
            continue
        if not meant and op.project == side:
            if not found.own:
                out.append(op)  # the answer put it across sides itself: left as it is, for the check that refuses it
                continue
            why = FiledBy(by="message", word=found.word, project=found.project)
            out.append(sides.filed(op, project=found.project, filed_by=why))
            continue
        why = op.filed_by or FiledBy(by="given", project=op.project)
        changed = op.model_copy(update={"filed_by": why.model_copy(update={"suggested": project})})
        changed._engine_filed = op._engine_filed  # still the engine's own filing when it was
        out.append(changed)
    return out


def _someone_elsewhere(op: Any, side: str, view: Any, cfg: Any, people: Any, sender: str | None) -> bool:
    """Whether an item names somebody, other than the person and the writer, whose sides don't include this one."""
    with people.on_step(lambda: None):
        named_people = [people.resolve(name) for name in sides._named(op) if people.tells_side(name)]
    for found in named_people:
        if found.status == "ok" and found.person and found.person not in (people.pm, sender):
            held = sides.sides_of_person(view, cfg, people, found.person)
            if held and side not in held:
                return True
    return False
