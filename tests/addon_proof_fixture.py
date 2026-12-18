"""Shared setup for the add-on proofs (S-0954 part b3, S-0887): the two synthetic add-ons in
`tests/fixtures/plugins/proof_pub` (like a publishing pack) and `proof_proj` (like a project pack), opened through the
public test kit, a made-up mail service the project add-on's channel reaches, and the helpers that draft, approve and
send an act the way the person does. Names, ids and addresses come from the workspace's own fixtures; every address is
on example.com."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

import engine.net
from engine import acts
from engine.applier import apply_as_person
from engine.config.schema import WatchSource
from engine.publisher import Publisher
from engine.storage import WriteContext

FIXTURES = Path(__file__).parent / "fixtures" / "plugins"
PUB = FIXTURES / "proof_pub"
PROJ = FIXTURES / "proof_proj"
NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
MAILBOX = "work-mail"
ACCOUNT = f"mailbox:{MAILBOX}"
CHANNEL = "proof-proj/channel"
TEXT = "The ferry left at dawn.\n\nNobody on the pier waved.\n\nThe gulls followed it out.\n"
_PM = WriteContext(actor="pm", trust="trusted", op="test.setup")
_ENGINE = WriteContext(actor="engine", trust="untrusted", op="test.setup")


class Service:
    """The made-up mail service the project add-on's channel posts to: every request it was asked, in order."""

    def __init__(self, monkeypatch: Any) -> None:
        self.asked: list[dict[str, Any]] = []
        monkeypatch.setattr(engine.net, "TRANSPORT", httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(json.loads(request.content))
        return httpx.Response(200, json={"id": f"service-{len(self.asked)}"})


def people(ws: Any) -> list[str]:
    """The ids of the people other than the one whose workspace it is, as the fixtures give them."""
    me = ws.cfg.workspace.user.person
    return [p.id for p in ws.store.read().list("person") if p.id != me]


def set_address(ws: Any, person: str, address: str) -> None:
    with ws.store.transaction() as tx:
        found = tx.get("person", person)
        reach = {**(found.data.get("how_to_reach") or {}), "email": address}
        tx.update("person", person, {"how_to_reach": reach}, _PM, read_version=found.version)


def chapter(ws: Any, title: str = "One", text: str = TEXT, reader: str | None = None) -> Any:
    """A chapter made as the person makes one (their own change, applied at once)."""
    op: dict[str, Any] = {"op": "proof-pub/add-chapter", "title": title, "text": text}
    if reader:
        op["reader"] = reader
    done = ws.apply([op])
    assert done.status == "applied", done.refused
    return [c for c in ws.view("proof-pub").list("proof-pub/chapter") if c.data["title"] == title][-1]


def notes(ws: Any) -> list[tuple[str, str]]:
    """What the project add-on has noted, in order: (title, text)."""
    return [(n.data["title"], n.data.get("text") or "") for n in ws.view("proof-proj").list("proof-proj/note")]


class Acting:
    """Draft, say yes to and send acts through the project add-on's channel, as the person and the publisher do."""

    def __init__(self, ws: Any, *, account_on: bool = True) -> None:
        self.ws = ws
        ws.cfg.watch.sources.append(WatchSource(id=MAILBOX, connector="mailbox", label="Work mail"))
        if account_on:
            ws.cfg.watch.acting.append(ACCOUNT)
        self.pm = ws.cfg.workspace.user.person
        self.ana = people(ws)[0]
        set_address(ws, self.ana, "ana.recipient@example.com")
        self.keys = iter(f"attempt-{n}" for n in range(1, 99))
        self.publisher = Publisher(ws.store, ws.cfg, now=lambda: NOW, new_key=lambda: next(self.keys))

    def person_op(self, ops: list[dict[str, Any]], summary: str = "The person's choice") -> str:
        return apply_as_person(self.ws.store, self.ws.cfg, ops, summary)

    def draft(self, body: str = "The proofs ship on Monday.", subject: str = "The proofs", **more: Any) -> str:
        op = {
            "op": "act.draft",
            "channel": CHANNEL,
            "account": ACCOUNT,
            "target": {"kind": "message", "recipients": [{"person": self.ana, "kind": "email"}]},
            "parts": {"subject": subject, "body": body},
            **more,
        }
        cs = self.person_op([op], "Drafted an act")
        return self.ws.store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]

    def act(self, act_id: str) -> dict[str, Any]:
        return self.ws.store.read().get("act", act_id).data

    def fingerprint(self, act_id: str) -> str:
        return acts.current_fingerprint(self.ws.store.read(), self.ws.store.plugins, self.act(act_id))[0]

    def yes(self, act_id: str) -> str:
        called = acts.callouts(self.ws.store.read(), self.pm, self.act(act_id), act_id=act_id)
        op = {
            "op": "act.approve",
            "id": act_id,
            "fingerprint": self.fingerprint(act_id),
            "acknowledged": [c.key for c in called],
        }
        return self.person_op([op], "Said yes")

    def edit(self, act_id: str, **parts: str) -> str:
        found = self.ws.store.read().get("act", act_id)
        merged = {**found.data["parts"], **parts}
        return self.person_op(
            [{"op": "act.edit", "id": act_id, "read_version": found.version, "parts": merged}], "Edited the act"
        )

    def send(self, act_id: str) -> Any:
        return self.publisher.send(act_id)
