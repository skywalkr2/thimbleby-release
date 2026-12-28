"""The route behind the Hand in sheet (design 6.32, "One submission"): everything one press sends, in one request.

The request body is one line of JSON (`HandInSheet`: the note, what was pasted, and each file's name, type and size)
and then the files' bytes, one after another in that order. It is saved whole or refused whole."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from api.schemas import HandedPart, HandedSheet, HandInSheet, PointedView
from api.scoped import read_scoped
from engine import pointed_parts, submission, transcribe
from engine.config import Config
from engine.intake import IntakeError
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.worker import Events, Worker

#: The longest first line taken, in bytes: the person's words, with room to spare over the largest input that is read.
_HEAD_BYTES = 16 * 1024 * 1024


async def _read(request: Request, cfg: Config) -> tuple[HandInSheet, list[submission.GivenFile]]:
    """The sheet as it was sent. A file larger than the setting for it is refused by its name before its bytes are
    read, and so is a body that isn't what its first line says."""
    body = bytearray()
    sheet: HandInSheet | None = None
    start = room = 0
    async for chunk in request.stream():
        body += chunk
        if sheet is None:
            end = body.find(b"\n")
            if end < 0:
                if len(body) > _HEAD_BYTES:
                    raise HTTPException(status_code=413, detail=said("routes.handin_unreadable"))
                continue
            sheet = _head(bytes(body[:end]))
            _sizes(cfg, sheet)
            start, room = end + 1, sum(f.size for f in sheet.files)
        if len(body) - start > room:
            raise HTTPException(status_code=422, detail=said("routes.handin_unreadable"))
    if sheet is None or len(body) - start != room:
        raise HTTPException(status_code=422, detail=said("routes.handin_unreadable"))
    files = []
    for given in sheet.files:
        media_type = given.media_type.split(";", 1)[0].strip().lower()
        files.append(submission.GivenFile(given.name, media_type, bytes(body[start : start + given.size])))
        start += given.size
    return sheet, files


def _head(line: bytes) -> HandInSheet:
    try:
        return HandInSheet.model_validate_json(line)
    except ValidationError:
        raise HTTPException(status_code=422, detail=said("routes.handin_unreadable")) from None


def _sizes(cfg: Config, sheet: HandInSheet) -> None:
    for given in sheet.files:
        sound = transcribe.audio_type(given.name, given.media_type) is not None
        cap = cfg.steward.capture.max_audio_mb if sound else cfg.storage.files.max_file_mb
        if given.size > cap * 1024 * 1024:
            raise HTTPException(status_code=413, detail=said("routes.too_large", name=given.name, limit=cap))


def build_handin_router(ws: Any, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    @r.post(
        "/handin/sheet",
        openapi_extra={
            "requestBody": {
                "required": True,
                "description": "One line of JSON (`HandInSheet`), then each file's bytes in the order it names them.",
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def hand_in(request: Request) -> HandedSheet:
        """Hand in the note, what was pasted and every file together: one request, saved whole or not at all. A file
        that can't be taken refuses all of it, by its name. A file nothing here can read is kept and said to be unread,
        and the rest is read without it. The same sheet sent twice under one `key` is handed in once."""
        sheet, files = await _read(request, cfg)
        try:
            handed = await asyncio.to_thread(
                submission.hand_in,
                ws,
                store,
                cfg,
                worker.router_factory(),
                note=sheet.note,
                pasted=sheet.pasted,
                files=files,
                mine=sheet.mine,
                brought=sheet.brought,
                project=sheet.project,
                data_level=sheet.data_level,
                key=sheet.key,
                now=worker.now(),
            )
        except (StoreError, IntakeError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        if handed.request is not None:
            worker.poke()
        kept = {"pointed": handed.pointed, "project": sheet.project}
        found = pointed_parts.describe(store, cfg, kept) if handed.pointed else None
        return HandedSheet(
            request=handed.request,
            source=handed.source,
            files=[
                HandedPart(kind=p["kind"], name=p["name"], state=p["state"], file=p["file"], reason=p["reason"])
                for p in handed.parts
                if p["kind"] != "pasted"
            ],
            pointed=PointedView(**found) if found else None,
        )

    return r
