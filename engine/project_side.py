"""The side a project the assistant suggests goes on (design 6.18, 6.32).

A person who runs a business gets its mail in any of their mailboxes, so the mailbox alone doesn't say which side new
work is on. Beside the mailbox, what a suggested project names is looked at: who is in it and in the work under it, who
wrote, and the sides and projects its words name. When all of it says one side, the project is suggested there. When
two differ the assistant doesn't choose: the person is asked once, with those sides as the answers.

- **The person's word stands.** A rule for the sender decides alone, and a side they moved this conversation's work off
  is left out.
- **Personal and the person's own businesses alone.** A job never gives or gets anything this way: mail in a job's
  mailbox stays on the job, and a job named in other mail is not offered.
- **Nothing crosses with the question.** It holds the project's own name and the names of the sides: never what pointed
  to a side, nor any words of the message.

It is the same for work the assistant gathers under a name from what is filed under Personal (`engine/areas.py`)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from engine import filing, mail_project, sides, whose
from engine.new_refs import referenced
from engine.ops import ProjectAddOp

#: What a yes without a side is told, when the person is asked for one.
SAY_WHICH = "Say which side it goes on first."


def suggested(ops: list[Any], view: Any, ctx: Any) -> list[Any]:
    """The ops with each project a message suggests put on the side its work is on, or on none when the person is to be
    asked. One the assistant put inside a project there is, or that takes projects into it, is left as it is."""
    tops = set(sides.side_ids(view, ctx.cfg))
    out = list(ops)
    for i, op in enumerate(ops):
        if not isinstance(op, ProjectAddOp) or op.children or (op.parent and op.parent not in tops):
            continue
        found = choices(ops, i, view, ctx)
        if found:
            out[i] = op.model_copy(update={"parent": found[0] if len(found) == 1 else None})
    return out


def asks(ops: list[Any], i: int, view: Any, ctx: Any) -> dict[str, Any] | None:
    """What a suggested project that waits for the person asks beside its yes: the sides it could be on, or None."""
    if ctx.actor == "pm" or not isinstance(ops[i], ProjectAddOp) or ops[i].parent or ops[i].children:
        return None
    found = choices(ops, i, view, ctx)
    return {"sides": list(found)} if len(found) > 1 else None


def choices(ops: list[Any], i: int, view: Any, ctx: Any) -> tuple[str, ...]:
    """The sides a project a message suggests could be on, in the sides' order: one when all that is known agrees, none
    when the message came from no mailbox that serves a side."""
    cfg, source_id = ctx.cfg, ctx.inputs.source
    source = view.get("source", source_id) if source_id else None
    watched = (source.data.get("watched") if source is not None else None) or {}
    if not watched.get("source") or not whose._message(view, source.data):
        return ()
    boxes = (watched["source"], *(watched.get("also_in") or []))
    served = {side for box in boxes for side in sides.watch_source_sides(view, cfg, box)}
    open_sides = mail_project.own_life(view, cfg)
    if not served or not served <= open_sides:
        return tuple(served) if len(served) == 1 else ()
    ruled = whose.ruled(view, cfg, source_id)
    if ruled is not None and ruled[0] in open_sides:
        return (ruled[0],)
    said = _pointed(ops, i, view, ctx, whose.sender_of(view, ctx.people, source).person) & open_sides
    said = {side for side in said if not filing.moved_off(view, cfg, source, side)}
    found = said if said and len(served) > 1 and said <= served else served | said
    return tuple(side for side in sides.side_ids(view, cfg) if side in found)


def _pointed(ops: list[Any], i: int, view: Any, ctx: Any, sender: str | None) -> set[str]:
    """The sides that who and what a suggested project names say: the project, the work under it, and the message's own
    words."""
    op, people = ops[i], ctx.people
    under = [o for o in ops if isinstance(o, sides._FILED) and any(n == i for n, _ in referenced(o.project))]
    names = [r.person for r in op.roles] + [name for o in under for name in sides._named(o)]
    with people.on_step(lambda: None):
        known = [people.resolve(name) for name in names if people.tells_side(name)]
    persons = {r.person for r in known if r.status == "ok" and r.person} | ({sender} if sender else set())
    found: set[str] = set()
    for person in persons - {people.pm}:
        held = sides.sides_of_person(view, ctx.cfg, people, person)
        found |= set(held) if len(held) == 1 else set()
    texts = [op.name, op.summary, mail_project.own_words(ctx.inputs.raw_input)]
    texts += [getattr(o, name, None) for o in under for name in ("title", "text")]
    return found | _in_words(view, ctx.cfg, people, texts)


def _in_words(view: Any, cfg: Any, people: Any, texts: Iterable[str | None]) -> set[str]:
    """The sides these texts name, by their own name or by a project on them."""
    text = "\n".join(t for t in texts if t)
    projects, named = mail_project._all_named(view, cfg, people, text, enough=mail_project._says_enough)
    return {side for side, _ in projects.values()} | named


def of_items(view: Any, cfg: Any, name: str, items: Iterable[tuple[str, str]], people: Any) -> tuple[str, ...]:
    """The sides work gathered under a name from what is filed under Personal could be on, in the sides' order: Personal
    alone when nothing in it says another. `items` are the records, as (kind, id)."""
    personal = sides.personal_project(view, cfg)
    if personal is None or not sides.side_list(view, cfg):
        return (personal,) if personal else ()
    found: set[str] = {personal}
    texts = [name]
    for kind, record_id in items:
        record = view.get(kind, record_id)
        if record is None:
            continue
        data = record.data
        texts += [data.get("title"), data.get("text")]
        meant = (data.get("filed_by") or {}).get("suggested")
        if meant and (side := sides.side_of_project(view, cfg, meant)):
            found.add(side)
        source = view.get("source", data["source"]) if data.get("source") else None
        persons = {o.get("person") for o in data.get("owners") or []} | {
            *(data.get("promised_to") or []),
            data.get("to"),
        }
        if source is not None:
            persons.add(whose.sender_of(view, people, source).person)
        for person in persons - {people.pm, None}:
            held = sides.sides_of_person(view, cfg, people, person)
            found |= set(held) if len(held) == 1 else set()
    found |= _in_words(view, cfg, people, texts)
    found &= mail_project.own_life(view, cfg)
    return tuple(side for side in sides.side_ids(view, cfg) if side in found)
