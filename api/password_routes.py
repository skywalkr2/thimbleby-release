"""The passwords and codes the app keeps (design 6.7, 7.9): the list, one shown at the person's press, and what they say
of one. The list's answer never holds a value, and no refusal repeats one."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response

from api.schemas import (
    PasswordChanged,
    PasswordKeepIn,
    PasswordOf,
    PasswordRow,
    PasswordShown,
    PasswordsView,
    PasswordWhere,
)
from api.scoped import read_scoped
from engine import secret_list, secret_marks
from engine.applier import apply_as_person
from engine.config import Config
from engine.route_words import refusal_words
from engine.storage import Store, StoreError
from engine.worker import Events


def build_password_router(cfg: Config, store: Store, events: Events) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def refused(err: Exception) -> HTTPException:
        return HTTPException(status_code=409, detail=refusal_words(err))

    def apply(op: dict[str, Any], summary: str) -> PasswordChanged:
        done = PasswordChanged(changeset=apply_as_person(store, cfg, [op], summary))
        events.wrote()
        return done

    @r.get("/passwords")
    def passwords() -> PasswordsView:
        """Every password and code kept, by name, without its value."""
        rows = [
            PasswordRow(
                id=row.id,
                version=row.version,
                name=row.name,
                earlier=row.earlier,
                where=PasswordWhere(kind=row.where.kind, id=row.where.id, title=row.where.title) if row.where else None,
            )
            for row in secret_list.rows(store, cfg)
        ]
        return PasswordsView(rows=rows)

    @r.post("/passwords/show")
    def show(body: PasswordOf, response: Response) -> PasswordShown:
        """The value of one, for the person who pressed Show; no copy of the answer is kept."""
        response.headers["Cache-Control"] = "no-store"
        try:
            return PasswordShown(value=secret_list.value_of(store, cfg, body.id, body.version))
        except StoreError as err:
            raise refused(err) from None

    @r.post("/passwords")
    def keep(body: PasswordKeepIn) -> PasswordChanged:
        """Remember one the person typed or picked, or change one, with Undo."""
        try:
            secret_marks.check(body.name, body.value)
            if body.instead is not None:
                op = secret_list.change(store, cfg, body.instead.id, body.instead.version, body.name, body.value)
                return apply(op, "Changed a password or code")
            op = {"op": "secret.keep", "name": body.name, "value": body.value}
            op |= {"record": body.record.model_dump()} if body.record is not None else {"fact": True}
            return apply(op, "Remembered a password or code")
        except StoreError as err:
            raise refused(err) from None

    @r.post("/passwords/not-one")
    def not_one(body: PasswordOf) -> PasswordChanged:
        """Say that one is no password or code, with Undo."""
        try:
            return apply(secret_list.not_one(store, cfg, body.id, body.version), "Not a password or code")
        except StoreError as err:
            raise refused(err) from None

    return r
