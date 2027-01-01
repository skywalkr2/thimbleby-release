"""Whether a question the assistant put to the person about who someone is, or who owes something, still has anything
waiting for its answer. Plain reads over the records."""

from __future__ import annotations

from typing import Any


def waits_on_nothing(view: Any, question: Any) -> bool:
    """Whether nothing waits for a question's answer: a "Pick an owner" question whose action is gone (undone), a
    question about who a name is whose to-dos all ended or are gone, or a question asking what a term means, which only
    adds a glossary term when answered."""
    resolves = question.data.get("resolves") or {}
    if resolves.get("kind") == "term":
        return True
    if resolves.get("kind") == "held-op":
        # Only one asked about to-dos already made can come to nothing: a step still held is waiting for it.
        still = [view.get("action", action_id) for action_id in resolves.get("actions") or []]
        ended = bool(still) and not any(a is not None and a.data["status"] in ("open", "held") for a in still)
        return ended and not held_on(view, question)
    return resolves.get("kind") == "owner" and view.get("action", resolves.get("action")) is None


def asked_for_todos(view: Any, questions: Any = None) -> dict[str, dict[str, Any]]:
    """The to-dos made while the app still asks who a name in them is, each with that open question: its id, the name as
    the note or message writes it, the people it could be, and which part of the to-do waits for it (`owner`, who
    does it, or `to`, whom it is for). `questions` are the questions when the caller has read them already."""
    found: dict[str, dict[str, Any]] = {}
    if questions is None:
        questions = view.find("question", {"kind": "routing", "status": "open"})
    for q in questions:
        if q.data.get("kind") != "routing" or q.data["status"] != "open":
            continue
        resolves = q.data.get("resolves") or {}
        if resolves.get("kind") != "held-op" or not resolves.get("name"):
            continue
        for action_id in resolves.get("actions") or []:
            action = view.get("action", action_id)
            if action is None or action.data["status"] not in ("open", "held") or action_id in found:
                continue
            named = str(resolves["name"]).strip().casefold()
            change = view.get("changeset", resolves.get("changeset"))
            step = next(
                (
                    o["op"]
                    for o in (change.data["ops"] if change is not None else [])
                    if any(r.get("id") == action_id for r in o.get("records") or [])
                ),
                {},
            )
            for_them = named in [str(n).strip().casefold() for n in step.get("promised_to") or []]
            options = [view.get("person", p) for p in q.data.get("options") or []]
            found[action_id] = {
                "question": q.id,
                "name": str(resolves["name"]),
                "part": "to" if for_them else "owner",
                "options": [{"id": p.id, "name": str(p.data["full_name"])} for p in options if p is not None],
            }
    return found


def only_the_person_closes(question: Any) -> bool:
    """Whether a question tells of items that couldn't be read. The person puts it away with Done; nothing a message
    says, and nothing the assistant decides, takes it off their list."""
    return (question.data.get("resolves") or {}).get("kind") == "watch_unreadable"


def may_change(view: Any, question: Any) -> list[str]:
    """What the person may do to an open question besides answering it: say it another way, give it to somebody else,
    drop it. One the app asks itself keeps its words and its reader, and one something waits on is answered instead of
    dropped. The screens offer what this says, and the applier refuses the rest."""
    from engine.document_author import is_about_author

    if not question.data.get("resolves"):
        return ["reword", "reroute", "drop"]
    theirs = only_the_person_closes(question) or is_about_author(question.data)
    return ["drop"] if theirs or waits_on_nothing(view, question) else []


def held_on(view: Any, question: Any) -> bool:
    """Whether a step of the change that asked who a name is still waits, not made, for the answer."""
    changeset = view.get("changeset", question.data["resolves"].get("changeset"))
    return changeset is not None and any(
        o["status"] == "held" and o.get("question") == question.id for o in changeset.data["ops"]
    )
