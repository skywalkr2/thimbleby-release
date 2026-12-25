"""API routes for whose words a document holds (design 6.32, "Whose words a document holds"): the person's answer to the
question about it, with Undo, and the answers kept, which Knowledge lists and the person can remove there.

The answer is the press on this route and nothing else: no op writes one, so nothing the assistant reads can."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException

from api.schemas import DocumentAnswered, DocumentAuthorView, Ok
from api.scoped import read_scoped
from engine import document_author
from engine.config import Config
from engine.route_words import refusal_words
from engine.storage import Store, StoreError
from engine.worker import Events, Worker


def build_document_router(ws: Any, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def guard(fn: Any) -> Any:
        try:
            return fn()
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None

    @r.post("/documents/answer/{question_id}/undo")
    def undo(question_id: str) -> Ok:
        """Take the answer back: the question is open again, and what the answer let in is held again."""
        guard(lambda: document_author.take_back(store, cfg, question_id))
        events.wrote()
        return Ok(ok=question_id)

    @r.post("/documents/answer/{question_id}/{who}")
    def answer(question_id: str, who: Literal["mine", "theirs"]) -> DocumentAnswered:
        """The person's answer to "Did you write this?": they wrote the documents, or somebody else did. It is kept for
        those files, or for the name when it is somebody else's. "mine" lets in what was held from them only because
        they weren't the person's words; nothing is read again."""
        done = guard(lambda: document_author.answer(ws, store, cfg, question_id, who == "mine", now=worker.now()))
        events.wrote()
        return DocumentAnswered(question=question_id, let_in=done.let_through)

    @r.get("/knowledge/documents")
    def kept() -> list[DocumentAuthorView]:
        """What the person answered about whose words documents hold, the latest first."""
        return [
            DocumentAuthorView(
                id=record.id,
                name=document_author.shown(record.data["name"]),
                files=[f["title"] for f in record.data["files"]],
                mine=record.data["mine"],
                answered_at=record.data["answered_at"],
            )
            for record in document_author.answers(store.read())
        ]

    @r.post("/knowledge/documents/{record_id}/remove")
    def remove(record_id: str) -> Ok:
        """Take an answer away: later files are asked about again. What was read stays as it was."""
        guard(lambda: document_author.remove(store, record_id))
        events.wrote()
        return Ok(ok=record_id)

    @r.post("/knowledge/documents/{record_id}/put-back")
    def put_back(record_id: str) -> Ok:
        """Undo of taking an answer away."""
        guard(lambda: document_author.put_back(store, record_id))
        events.wrote()
        return Ok(ok=record_id)

    return r
