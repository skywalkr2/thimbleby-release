"""What each screen's reads are made from, worked out from the code: the address each query family of the web app reads
(from `web/src`), and the kinds of record the answer to that address is made from (watched at the database while a small
workspace answers it). `tests/test_live_table.py` holds the live table (`web/src/lib/live-table.json`) against it."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from engine import texts
from engine.records import REGISTRY
from engine.storage import Store, WriteContext

WEB = Path(__file__).parents[1] / "web" / "src"
TABLE = WEB / "lib" / "live-table.json"
#: What an add-on's own kind of record (its name has a slash) is called in the table.
ADDON = "add-on"

_METHOD = re.compile(r"^  (\w+): (?:async )?\(", re.M)
_KEY = re.compile(r'\[\s*"([\w-]+)"(?:\s*,\s*"([\w-]+)")?')


# ---- the web app: which address each family reads --------------------------------------------------------------------


def _source_files() -> Iterator[Path]:
    for path in sorted(WEB.rglob("*.ts*")):
        if ".test." not in path.name and "fixtures" not in path.as_posix() and path.name != "schema.d.ts":
            yield path


def _addresses(expression: str) -> set[str]:
    """The addresses a client method asks for, with `{}` for each part filled in and no query: a method that picks
    between two spellings gives both."""
    found = set()
    for text in re.findall(r'"([^"]*)"|`((?:[^`$]|\$\{(?:[^{}`]|`[^`]*`|\{[^}]*\})*\}|\$)*)`', expression):
        raw = text[0] or text[1]
        whole = re.sub(r"\$\{(?:[^{}`]|`[^`]*`|\{[^}]*\})*\}", "{}", raw).split("?")[0]
        # A part filled in only to add a query (`acts${text}`) is no part of the address.
        whole = re.sub(r"(?<=[\w}-])\{\}$", "", whole)
        if re.fullmatch(r"[\w{}./-]+", whole):
            found.add(whole)
    return found


def client_reads() -> dict[str, set[str]]:
    """Each method of the web app's client that reads, and the addresses it reads."""
    text = (WEB / "lib" / "api.ts").read_text(encoding="utf-8")
    starts = [*_METHOD.finditer(text)]
    found = {}
    for at, start in enumerate(starts):
        body = text[start.start() : starts[at + 1].start() if at + 1 < len(starts) else len(text)]
        reads = [_addresses(part.split(");")[0]) for part in body.split('"GET",')[1:]]
        if reads:
            found[start[1]] = set().union(*reads)
    return found


def families(served: set[str]) -> dict[str, set[str]]:
    """Each query family of the web app, by the parts of its key that are words ("people", "today/queue"), and the
    addresses it reads (`served` holds the addresses the server has, with `{}` for each part filled in). A query whose
    key or address is not written beside it raises: name both where the query is made."""
    methods = client_reads()
    found: dict[str, set[str]] = defaultdict(set)
    unread = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        for query in re.finditer(r"\bqueryFn\b", text):
            before = text[max(0, query.start() - 400) : query.start()]
            called = re.search(r"\bapi\.(\w+)", text[query.end() : query.end() + 300].split("queryKey")[0])
            if "queryKey" not in before or not called or called[1] not in methods:
                continue  # a read that asks for nothing of the server's, or one that is a write
            key = before[before.rindex("queryKey") + len("queryKey") :]
            if not (named := _KEY.search(key)):
                constant = re.match(r":\s*(\w+)\s*,", key)
                declared = constant and re.search(rf"\b{constant[1]}\b[^=\n]*=\s*(\[[^\]]*\])", text)
                named = _KEY.search(declared[1]) if declared else None
            addresses = methods[called[1]] & served
            if not named or not addresses:
                unread.append(f"{path.name}: {key.strip()[:60]} reads api.{called[1]}")
                continue
            found["/".join(part for part in named.groups() if part)] |= addresses
    if unread:
        raise AssertionError(f"queries whose family or address can't be read from the code: {unread}")
    return dict(found)


# ---- the server: which kinds of record each answer is made from ------------------------------------------------------


def _kinds_named(statement: str) -> set[str]:
    """The kinds of record one statement reads; "*" when it reads records or their history without naming a kind."""
    if not re.search(r"\b(records|ledger)\b", statement):
        return set()
    kinds = set(re.findall(r"\bkind\s*=\s*'([^']+)'", statement))
    for group in re.findall(r"\bkind\s+IN\s*\(([^)]*)\)", statement, re.I):
        kinds |= set(re.findall(r"'([^']+)'", group))
    if kinds:
        return kinds
    if re.search(r"\browid IN\b", statement):  # the rows a statement just before, which named the kind, found
        return set()
    # The history of one change is read by the change's id: it moves only with that change.
    return {"changeset"} if re.search(r"\bledger\b.*\bchangeset\s*(=|IN)", statement, re.S) else {"*"}


@contextmanager
def watching(store: Store) -> Iterator[set[str]]:
    """The kinds of record read, on any thread, while the block runs."""
    seen: set[str] = set()

    def note(statement: str) -> None:
        seen.update(ADDON if "/" in kind else kind for kind in _kinds_named(statement))

    real = type(store)._conn.fget

    def watched(self: Store) -> Any:
        conn = real(self)
        if self is store:
            conn.set_trace_callback(note)
        return conn

    type(store)._conn = property(watched)  # type: ignore[assignment,method-assign]
    try:
        yield seen
    finally:
        type(store)._conn = property(real)  # type: ignore[assignment,method-assign]
        for conn in store._all:
            conn.set_trace_callback(None)


#: The kind of record each address with one part filled in is about; None for the one filled in with a kind's own name.
#: An address of the table's screens that is not here is refused by the test, so a new one is asked for too.
ABOUT = {
    "changes/{}": "request",
    "kinds/{}": None,
    "people/{}/memberships": "person",
    "promises/{}": "action",
    "requests/{}/accounts": "request",
    "sides/{}/holidays": "project",
    "sides/{}/people": "project",
    "sources/{}": "source",
    "text-versions/{}/review": "text_version",
}
#: Reads whose address names a record, of any kind, in its query.
OF_ANY_RECORD = frozenset({"record", "plugin-actions", "task-kinds", "texts", "working-copies"})


#: The addresses that answer about one list, with the list they are asked about here.
OF_A_LIST = {"left-out": "open-items"}

#: The addresses that answer about the records they are given, with the name they are given by and the kind.
OF_RECORDS = {"brief/closed": ("todo", "action")}


def asked(address: str, ids: dict[str, list[str]]) -> list[tuple[str, str | None]]:
    """What to ask for an address, each with the kind of record it is about (None when it is about none): the one
    address there is, or one for each record it may be about."""
    if address in OF_ANY_RECORD:
        return [(f"/api/{address}?kind={kind}&id={held[0]}&field=text", kind) for kind, held in ids.items()]
    if address in OF_A_LIST:
        return [(f"/api/{address}?list={OF_A_LIST[address]}", None)]
    if address in OF_RECORDS:
        name, kind = OF_RECORDS[address]
        return [(f"/api/{address}?{'&'.join(f'{name}={one}' for one in ids[kind])}", kind)]
    if "{}" not in address:
        return [(f"/api/{address}", None)]
    assert address in ABOUT, f"say in ABOUT which kind of record /api/{address} is about, so it can be asked"
    about = ABOUT[address]
    return [(f"/api/{address.replace('{}', one)}", about) for one in (ids.get(about, []) if about else ids)]


# ---- a small workspace with every kind of record in it ---------------------------------------------------------------


def one_of_each(store: Store, now: datetime, ids: dict[str, str]) -> None:
    """Writes one record of every kind the fixture's own history has none of, so no answer stops before it reads the
    kinds it is made from. `ids` names the fixture's person, project, action, request and changeset they hang on."""
    at = now.isoformat()
    day = now.date()
    knowledge = {"text": "Said once.", "origin": "person", "learned_at": at}
    message = {"sender": "a@example.com", "received": at, "message_id": "m1"}
    text = {"owner_kind": "action", "owner_id": ids["action"], "field": "text", "format": "plain"}
    text["sha256"] = texts.store_text(store, "The words of a draft.")
    made: dict[str, dict[str, Any]] = {
        "act": {"channel": "copy", "target": {"kind": "message", "action": "send"}},
        "answer": {"request": ids["request"], "text": "Yes."},
        "area_offer": {
            "name": "Printing",
            "why": "Two items name it.",
            "items": [{"kind": "action", "id": ids["action"]}],
            "offered_at": at,
        },
        "audit_entry": {"kind": "sign_in", "subject": "account", "at": at},
        "copy": {"kind": "follow_up", "text": "Any news?", "at": at},
        "document_author": {"mine": True, "answered_at": at},
        "file": {"name": "a.pdf", "media_type": "application/pdf", "size": 1, "sha256": "0" * 64, "added_at": at},
        "gate_sample": {
            "drawn_at": at,
            "since": (day - timedelta(days=7)).isoformat(),
            "until": day.isoformat(),
            "seed": "1",
            "candidates": 1,
            "size": 1,
        },
        "glossary_entry": {**knowledge, "term": "Galley", "meaning": "A first proof."},
        "job_run": {"plugin": "example", "job": "example/job", "started_at": at, "outcome": "ok"},
        "kept_secret": {"name": "Wifi password", "value": "blue river stone"},
        "lesson": knowledge,
        "look": {"at": at},
        "mail_header": {"source": "inbox", "key": "1", "message": message, "seen_at": at},
        "note": {"text": "The venue has a ramp."},
        "person_offer": {"name": "Ada Finch", "address": "ada@example.com", "why": "Wrote twice.", "offered_at": at},
        "promise_count": {"day": day.isoformat(), "present": 1, "missed": 0, "at": at},
        "report": {"request": ids["request"], "title": "A request", "text": "No op does this."},
        "routing_entry": {**knowledge, "topic": "Printing", "person": ids["person"]},
        "screen_look": {"screen": "handled", "at": at},
        "setting_change": {"key": "ui.density", "at": at},
        "setting_proposal": {"request": ids["request"], "key": "ui.density", "why": "Asked for."},
        "signal": {"kind": "reworded", "at": at, "refs": [ids["changeset"]]},
        "snapshot": {"source": "inbox", "key": "1", "title": "Proofs", "content_hash": "0" * 64, "seen_at": at},
        "standing_yes": {
            "person": ids["person"],
            "account": "stub",
            "address": "person@example.com",
            "channel": "mailbox",
            "form": "notice",
            "template": {"name": "notice", "version": "1"},
            "given_at": at,
        },
        "style_note": {**knowledge, "audience": "everyone", "observation": "Short."},
        "text_version": {**text, "number": 1, "source": "draft", "status": "pending", "created_at": at},
        "tool_run": {"plugin": "example", "tool": "check", "returncode": 0, "ran_at": at},
        "watch_run": {"source": "inbox", "started_at": at, "outcome": "ok"},
        "view": {"name": "printing", "label": "Printing", "side": ids["project"]},
        "week_plan": {"week": (day - timedelta(days=day.weekday())).isoformat()},
        "working_copy": {**text, "file": "FILE-1", "handed_at": at},
    }
    with store.transaction() as tx:
        for kind, data in made.items():
            if not tx.has(kind):
                tx.create(kind, data, WriteContext(actor="pm", trust="trusted", op="test"))
        missing = [kind for kind in REGISTRY if not tx.has(kind)]
    assert not missing, f"a kind of record with none in the small workspace: add one here: {missing}"


def table() -> dict[str, Any]:
    return json.loads(TABLE.read_text(encoding="utf-8"))


def mapped(table: dict[str, Any], family: str) -> bool:
    """Whether the table says what a family reads. One it says nothing of reads again after every change."""
    first = family.split("/")[0]
    return family in table["reads"] or first in table["reads"] or first in table["reads_its_own_kind"]


def named(table: dict[str, Any], family: str, kind: str) -> bool:
    """Whether a change to a record of this kind makes the family read again, by the table alone."""
    first = family.split("/")[0]
    return not mapped(table, family) or any(kind in table["reads"].get(one, []) for one in (family, first))
