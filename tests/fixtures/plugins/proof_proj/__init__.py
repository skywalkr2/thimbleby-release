"""A fictional add-on like a project pack, for the add-on proofs. It reads a made-up inbox (told the window of its first
read), shows how its sources stand on Today (the typed reads of the day's coverage and the sources' reading, declared in
its manifest), acts on a mailbox through a channel after the person's yes, and runs two jobs: one that uses what the
manuscript add-on offers through an interface, or says it is missing, and one that needs nothing. It imports only the
plugin API."""

from __future__ import annotations

import json
from typing import ClassVar, Literal

from pydantic import BaseModel

from engine.plugin_api import (
    ChannelFailed,
    ChannelSent,
    Choice,
    ItemFile,
    MessageDetails,
    OpModel,
    PluginMisuse,
    Poll,
    Proposal,
    Record,
    Settings,
    SourceItem,
    TodayLine,
)

INTERFACE = "proof-pub/manuscript"
USE = "proof-pub/manuscript@1"
SERVICE = "https://service.example.com"


class Config(Settings):
    pass


class Inbox(BaseModel):
    folder: str = "INBOX"
    items: list[dict[str, str]] = []
    made: str | None = None


class Note(Record):
    record_kind: ClassVar[str] = "proof-proj/note"
    prefix: ClassVar[str] = "PRN"
    title: str
    text: str = ""


class AddNote(OpModel):
    op: Literal["proof-proj/add-note"] = "proof-proj/add-note"
    writes: ClassVar[dict] = {"proof-proj/note": ("*",)}
    title: str
    text: str = ""


def add_note(op, writer, cfg):
    writer.create("proof-proj/note", {"title": op.title, "text": op.text})


def poll(settings, state, context):
    window = context.first_window
    items = [
        SourceItem(
            key=i["key"],
            title=i["title"],
            text=i["text"],
            files=(ItemFile(i["file_name"], "text/plain", i["file_text"].encode()),) if i.get("file_name") else (),
            message=MessageDetails(sender=i.get("sender"), received=i.get("received") or "2026-10-01T09:00:00+00:00")
            if i.get("file_name") or i.get("received")
            else None,
        )
        for i in settings.items
    ]
    with (context.workspace_root / "proof-window.jsonl").open("a") as out:
        out.write(json.dumps(None if window is None else window.days) + "\n")
    return Poll(items, {}, generated_at=settings.made)


def status_lines(view, settings):
    """How the sources stand, read through the two typed reads this add-on declares."""
    try:
        coverage = view.coverage()
        reading = view.reading()
    except PluginMisuse as err:
        return [TodayLine("proof-proj", f"Reads refused: {err.code}")]
    return [TodayLine("proof-proj", f"Coverage {coverage.state}; reading {reading.phase}")]


def send(act, attempt_key, context):
    if "forbidden" in act.parts.get("body", ""):
        return ChannelFailed("refused", "The service refused it.")
    answer = context.web.post(
        f"{SERVICE}/send",
        json={"key": attempt_key, "to": [r.address for r in act.recipients], **act.parts},
    )
    return ChannelSent(answer.json()["id"])


def with_manuscript(context):
    """Uses what the manuscript add-on offers through the interface, or notes that it is missing."""
    chapters = context.interface(USE)
    if chapters:
        titles = ", ".join(sorted(c.data["title"] for c in chapters))
        context.apply_op({"op": "proof-proj/add-note", "title": "Used the manuscript", "text": titles})
    else:
        context.apply_op(
            {"op": "proof-proj/add-note", "title": "Manuscript missing", "text": "No approved chapters were offered."}
        )


def unrelated(context):
    context.apply_op({"op": "proof-proj/add-note", "title": "Unrelated work ran"})


def place(target, context, choices):
    """Put someone on a side, change what they are there, or take them off it: a proposal the person reviews."""
    how, side, role = choices.get("how", "join"), choices.get("side", ""), choices.get("role", "reader")
    fields: dict = {"roles": [{"name": role}]}
    if choices.get("birthday"):
        month, day = choices["birthday"].split("-")
        fields["dates"] = [{"name": "Birthday", "month": int(month), "day": int(day)}]
    ops = {
        "join": {"op": "person.join", "id": target.id, "side": side, "fields": fields},
        "change": {"op": "person.membership", "id": target.id, "side": side, "fields": fields},
        "leave": {"op": "person.leave", "id": target.id, "side": side},
    }
    return Proposal(
        f"Place the person: {how}",
        ops=[ops[how]],
        choices=[
            Choice("how", "What to do", how, options=[("join", "Join"), ("change", "Change"), ("leave", "Leave")]),
            Choice("side", "Side", side, text=True),
            Choice("role", "Role", role, text=True),
            Choice("birthday", "Birthday (month-day)", choices.get("birthday", ""), text=True),
        ],
    )


def hold_until(target, context, choices):
    """Put a to-do on hold until a day the person names."""
    day = choices.get("day", "")
    op = {"op": "action.hold", "id": target.id, "waiting_for": "the printer", "until": day}
    return Proposal("Hold the to-do until " + day, ops=[op], choices=[Choice("day", "Day", day, text=True)])


def on_approved(payload, context):
    context.apply_op({"op": "proof-proj/add-note", "title": "A chapter was approved", "text": payload["title"]})


def on_file(payload, context):
    context.apply_op({"op": "proof-proj/add-note", "title": "A file arrived", "text": payload["kind"]})


def register(registrar):
    registrar.record_type(Note)
    registrar.op(AddNote, "data", add_note)
    registrar.connector("proof-proj/inbox", label="Made-up inbox", settings=Inbox, poll=poll, reads="mail")
    registrar.channel(
        "proof-proj/channel", "Made-up mail", ["message"], send, actions={"message": ["send"]}, accounts=["mailbox"]
    )
    registrar.task_kind("proof-proj/read-note", label="Read a note", ops=("action.add", "note"))
    registrar.task_kind("proof-proj/answer-back", label="Answer a question", ops=("answer", "question.keep_open"))
    registrar.task_kind("proof-proj/draft-message", label="Draft a message", ops=("act.draft", "note"))
    registrar.task_kind("proof-proj/ask-questions", label="Ask questions", ops=("question.add", "note"))
    registrar.task_kind("proof-proj/read-away", label="Read who is away", ops=("person.away", "note"))
    registrar.action("proof-proj/place", label="Place the person", run=place, on="person")
    registrar.action("proof-proj/hold-until", label="Hold until a day", run=hold_until, on="action")
    registrar.today("proof-proj/status", lines=status_lines)
    registrar.job("proof-proj/with-manuscript", every_minutes=60, run=with_manuscript)
    registrar.job("proof-proj/unrelated", every_minutes=60, run=unrelated)
    registrar.subscribe("proof-pub/manuscript.approved", on_approved)
    registrar.subscribe("file.added", on_file)
