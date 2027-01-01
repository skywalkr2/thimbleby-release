"""What a written answer points at (design 6.8 "An answer that points at evidence", 6.25).

The run judging a person's written answer to a question reads the saved links and files the answer's own words name, the
way an Ask does (`engine.pointed_parts`): the same bound, the same checks, on the question's own side, nothing fetched.
Rules decide only what is read, what is refused and what is named. Whether the answer settles the question, and whether
a reply leans on material the run wasn't given, is the run's judgment.

- A reference that wasn't read keeps the question open, whatever else the answer says: a close of that question by the
  run is refused (`unread_problem`).
- A reply that leans on material it names no link or file for ("See my comment on the ticket") is recorded by the run
  with `question.keep_open`: each entry is words that appear in the answer, and joins the request's unread references,
  so it shows exactly like a link that wasn't read. The op records why this one question stays open and does nothing
  else (`check`, `apply`).
- An answer that says what has to happen before the question can be answered ("The parcel hasn't come yet") is recorded
  by the run with the same op, in `waits_for`: the question is put off (`answer_hold.waits`), and nothing is unread.
- The unread references are shown where the person sees their answer's result (`shown`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from engine import answer_effect, answer_hold, pointed_parts
from engine.cleaning import normalize
from engine.untrusted import outside_block

#: The routes whose note is a written answer: the source kinds the judging run reads the person's words from.
ANSWER_KINDS = ("note:answered", "note:answered_for")


def answer_words(ws: Any, store: Any, request: Mapping[str, Any]) -> str | None:
    """The person's written answer as it was saved, for the request judging it (the first run and the redone one alike,
    whatever line the redone run carries as its note); None for any other request. Of an answer with pasted text in it,
    only the words they typed: what was pasted points at nothing for them."""
    reader = store.read()
    if answer_effect.judged_question(reader, request) is None:
        return None
    source = reader.get("source", request["source"])
    if source is None or source.data.get("kind") not in ANSWER_KINDS:
        return None
    if source.data.get("trust") != "trusted":
        first = request
        while (earlier := first.get("returned_from")) and (found := reader.get("request", earlier)) is not None:
            first = found.data
        return str(first.get("note") or "")
    from engine.intake import source_text

    return source_text(ws, store, request["source"])


def unread_of(request: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The references a request's own words pointed at that weren't read, as the request keeps them."""
    return list(((request or {}).get("pointed") or {}).get("unread") or [])


def named_gaps(unread: Iterable[Mapping[str, Any]]) -> str:
    """The unread references as written, for a message to the run: each in its own outside block, never as guidance."""
    return "; ".join(outside_block(str(gap["words"]), "words", inline=True) for gap in unread)


def unread_problem(view: Any, request_id: str, question_id: str, ops: Iterable[Any] = ()) -> str | None:
    """Why the run judging the answer to `question_id` can't close it, or None: a reference in the answer wasn't read,
    or the run itself said the answer leans on material it wasn't given (`question.keep_open` in the same change)."""
    if not request_id or not answer_effect.judging_answer(view, request_id, question_id):
        return None
    request = view.get("request", request_id)
    gaps = unread_of(request.data if request is not None else None)
    for other in ops:
        if getattr(other, "op", None) == "question.keep_open" and other.id == question_id:
            if other.waits_for and not other.unread:
                return f"the same answer says question {question_id} waits for something: give one of the two steps"
            gaps = [*gaps, *({"words": words} for words in other.unread)]
    if not gaps:
        return None
    return (
        f"the answer points at {named_gaps(gaps)}, which couldn't be read here, so question {question_id} stays open; "
        "say plainly which part couldn't be read and don't close it"
    )


def check(ctx: Any, view: Any, op: Any) -> list[str]:
    """The problems with a `question.keep_open` op as the applier sees it: it is for the one question whose answer this
    run is judging, and every entry is words that appear in that answer."""
    if not ctx.inputs.request or not answer_effect.judging_answer(view, ctx.inputs.request, op.id):
        return [f"question {op.id} isn't the one whose answer this run is judging; only that question can be kept open"]
    answer = normalize(f"{ctx.inputs.note}\n{ctx.inputs.raw_input}")
    return [
        f"the words {words!r} aren't in the answer; copy them exactly"
        for words in [*op.unread, *([op.waits_for] if op.waits_for else [])]
        if not normalize(words) or normalize(words) not in answer
    ]


def apply(tx: Any, op: Any, ctx: Any, w: Any) -> list[dict[str, Any]]:
    """Add each entry to the unread references of the request that judged the answer, as a reference that couldn't be
    read here, and put the question off when it waits for something. The question itself is reopened by the engine with
    the run's change (`answer_effect.reopen_with`), never by this op."""
    request = tx.get("request", ctx.inputs.request)
    if request is None:
        raise ValueError("the request this was said for is gone")
    put_off = answer_hold.waits(tx, ctx, op.id, op.waits_for, w) if op.waits_for else []
    if not op.unread:
        return put_off or [{"kind": "question", "id": op.id}]
    kept = dict(request.data.get("pointed") or {})
    unread = list(kept.get("unread") or [])
    have = {" ".join(str(gap["words"]).split()).casefold() for gap in unread}
    for words in op.unread:
        words = " ".join(words.split())
        if words.casefold() not in have:
            have.add(words.casefold())
            unread.append({"words": words, "reason": pointed_parts.UNREADABLE})
    kept |= {"read": kept.get("read") or [], "unread": unread}
    tx.update("request", request.id, {"pointed": kept}, w, read_version=request.version)
    return [{"kind": "request", "id": request.id}, *put_off]


def shown(store: Any, cfg: Any, question_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """For each of these open questions that came back from a judged answer with references not read, what the person
    is shown beside it (`pointed_parts.describe`: the parts read and the references that weren't, with where Paste it
    goes). The question names the judged answer that kept it open (`kept_open_by`, set when it was reopened and cleared
    by a later reopen or rewording), so a later answer that read everything shows nothing, and a question nobody kept
    open costs no read."""
    reader = store.read()
    found: dict[str, dict[str, Any]] = {}
    for question_id in sorted(set(question_ids)):
        question = reader.get("question", question_id)
        if question is None or question.data["status"] not in ("open", "sent") or not question.data.get("kept_open_by"):
            continue
        request = reader.get("request", question.data["kept_open_by"])
        if request is None or request.data.get("dismissed") or not unread_of(request.data):
            continue
        if (described := pointed_parts.describe(store, cfg, request.data)) is not None:
            found[question_id] = described
    return found
