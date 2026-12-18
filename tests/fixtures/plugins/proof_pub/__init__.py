"""A fictional add-on like a publishing pack, for the add-on proofs. It keeps the chapters of a made-up book (a long
text at the restricted data level), drafts a chapter with an outside name in its packet, copies text between chapters,
offers the approved chapters through an interface other add-ons may use, and raises an event when a chapter is
approved. It imports only the plugin API."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel

from engine.plugin_api import (
    LongText,
    OpModel,
    PacketParts,
    Part,
    Record,
    RefTo,
    Settings,
)

INTERFACE = "proof-pub/manuscript"
USE = "proof-pub/manuscript@1"


class Config(Settings):
    pass


class Chapter(Record):
    record_kind: ClassVar[str] = "proof-pub/chapter"
    prefix: ClassVar[str] = "PCH"
    data_level: ClassVar[str] = "restricted"
    title: str
    body: Annotated[str | None, LongText("plain")] = None
    reader: Annotated[str | None, RefTo("person")] = None
    approved: bool = False


class AddChapter(OpModel):
    op: Literal["proof-pub/add-chapter"] = "proof-pub/add-chapter"
    writes: ClassVar[dict] = {"proof-pub/chapter": ("*",)}
    title: str
    text: str = ""
    reader: Annotated[str | None, RefTo("person")] = None


class ApproveChapter(OpModel):
    op: Literal["proof-pub/approve-chapter"] = "proof-pub/approve-chapter"
    writes: ClassVar[dict] = {"proof-pub/chapter": ("approved",)}
    id: str
    read_version: int

    def describe(self) -> str:
        return "Approve the chapter for the book"


class CopyChapter(OpModel):
    op: Literal["proof-pub/copy-chapter"] = "proof-pub/copy-chapter"
    writes: ClassVar[dict] = {"proof-pub/chapter": ("body",)}
    source: str
    target: str
    source_version: int


class Item(BaseModel):
    project: str | None = None
    title: str
    chapter: str
    data_level: str = "internal"


class Approved(BaseModel):
    chapter: str
    title: str


def add_chapter(op, writer, cfg):
    made = writer.create("proof-pub/chapter", {"title": op.title, "reader": op.reader})
    if op.text:
        writer.set_text("proof-pub/chapter", made.id, "body", op.text)


def approve_chapter(op, writer, cfg):
    found = writer.update("proof-pub/chapter", op.id, {"approved": True}, read_version=op.read_version)
    writer.emit("proof-pub/manuscript.approved", {"chapter": found.id, "title": found.data["title"]})


def copy_chapter(op, writer, cfg):
    writer.copy_text(
        ("proof-pub/chapter", op.source, "body"),
        ("proof-pub/chapter", op.target, "body"),
        source_version=op.source_version,
    )


def items(view, settings):
    """An approved chapter is offered as a title anyone may read; a chapter still being written is offered only at the
    restricted level, which a reader not allowed that level never gets."""
    return [
        {
            "title": c.data["title"],
            "chapter": c.id,
            "data_level": "internal" if c.data.get("approved") else "restricted",
        }
        for c in view.list("proof-pub/chapter")
    ]


def packet(target, view, settings, note):
    reader = view.person_name_part(target.data.get("reader"))
    return PacketParts(
        stable=[Part("Style", "Plain sentences.", trusted=True)],
        request=[Part("Current text", view.text(target, "body")), Part("Reader", reader.text, trusted=reader.trusted)],
    )


def register(registrar):
    registrar.record_type(Chapter)
    registrar.op(AddChapter, "data", add_chapter)
    registrar.op(ApproveChapter, "data", approve_chapter)
    registrar.op(CopyChapter, "data", copy_chapter)
    registrar.task_kind(
        "proof-pub/draft-chapter",
        label="Draft the chapter",
        output="draft",
        field="body",
        on="proof-pub/chapter",
        packet=packet,
    )
    registrar.panel("proof-pub/chapters", title="Chapters", kind="proof-pub/chapter", columns=("title", "approved"))
    registrar.define_interface(INTERFACE, version="1.0", item=Item, events={"approved": Approved})
    registrar.provide_interface(USE, items=items)
