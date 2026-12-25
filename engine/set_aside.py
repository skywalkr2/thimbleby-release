"""Mail set aside as not work (design 6.5): the folder's contents, the person's corrections, and confirming.

Mail a triage rule sets aside, or the person sets aside by hand, is marked on its snapshot (`set_aside`) and never
queued for the assistant. The person can put it back ("This is work"), which hands it in like a change a rule closed. Or
they can confirm it was rightly set aside: the app then deletes the message's content (its subject, text, sender name
and any stored copy) once the undo window has passed, and keeps only a marker so the next read doesn't hand it in
again. Mail nobody answered for goes the same way once it has left Handled for you (`watch.handled_keep_days`); its
marker says it aged out, so it never reads as approved. Nothing here changes the mailbox itself.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from engine import reversal
from engine.route_words import said
from engine.storage import StoreError, WriteContext
from engine.triage import sender_address
from engine.web_address import openable
from engine.yaml_load import load_yaml

#: The sections a set-aside mail can be in. No sorting or screen sets mail aside as personal any more (personal mail is
#: handed in, filed under the Personal project); the section stays so a row an earlier version stored still lists, and
#: Undo of Treat as work puts such a row back as it was.
SECTIONS = ("personal", "sales", "notices")
#: The domains the core ships as public mail domains (see `is_public_domain`).
PUBLIC_DOMAINS_FILE = Path(__file__).parent / "defaults" / "public_mail_domains.yaml"
#: The rule name shown for mail the person set aside by hand.
BY_PERSON = "Set aside by you"
_PM = WriteContext(actor="pm", trust="trusted", op="set_aside.correct")
_UNDO = WriteContext(actor="pm", trust="trusted", op="set_aside.undo")
_CONFIRM = WriteContext(actor="pm", trust="trusted", op="set_aside.confirm")
_DELETE = WriteContext(actor="pm", trust="trusted", op="set_aside.delete")
#: The same deletion when nobody confirmed it: the item left the list with its days.
_AGED = WriteContext(actor="engine", trust="trusted", op="set_aside.delete")
#: How many items that aged out one pass deletes, so a long backlog never holds the database for long.
AGED_AT_ONCE = 50
#: The fields of a deleted message's records whose earlier values the ledger gives up.
_SNAPSHOT_FIELDS = ["title", "author", "link", "content_hash", "message"]
_SOURCE_FIELDS = ["title", "content_hash", "url", "watched"]

SECTION_WORDS = {"personal": "personal mail", "sales": "sales mail", "notices": "automated notices"}

#: The op that deletes a confirmed item's content, and the fields it redacts in the ledger, by record kind.
DELETE_OP = _DELETE.op
REDACTED_FIELDS = {"snapshot": _SNAPSHOT_FIELDS, "source": _SOURCE_FIELDS}


def domain_of(address: str) -> str:
    return address.rpartition("@")[2] if "@" in address else ""


def _normal_domain(domain: str) -> str:
    return str(domain).strip().lower().removeprefix("@").rstrip(".")


@cache
def _shipped() -> dict[str, Any]:
    return load_yaml(PUBLIC_DOMAINS_FILE.read_text(encoding="utf-8")) or {}


@cache
def shipped_public_domains() -> frozenset[str]:
    """The public mail domains the core ships, lower case."""
    return frozenset(_normal_domain(d) for d in _shipped().get("domains") or [])


@cache
def shipped_public_families() -> frozenset[str]:
    """The names of free mail services the core ships that run under many country endings, lower case."""
    return frozenset(_normal_domain(d) for d in _shipped().get("families") or [])


#: A country or generic ending: one or two short parts (`de`, `ca`, `co.uk`, `com.br`).
_ENDING = re.compile(r"[a-z]{2,3}(?:\.[a-z]{2,3})?")


def _in_family(domain: str) -> bool:
    """Whether the domain is a listed service's name followed only by a country or generic ending."""
    name, _, ending = domain.partition(".")
    return name in shipped_public_families() and bool(_ENDING.fullmatch(ending))


def public_domains(cfg: Any) -> frozenset[str]:
    """The shipped public mail domains plus the person's own (`watch.public_mail_domains_extra`)."""
    extra = {_normal_domain(d) for d in cfg.watch.public_mail_domains_extra}
    return shipped_public_domains() | extra - {""}


def is_public_domain(domain: str, cfg: Any) -> bool:
    """Whether this is a public mail domain, where anyone may have an address. It must be listed exactly, in any case:
    a subdomain of a listed domain is not public, because a company can run its own mail on one. A listed service's name
    with a country or generic ending is public too (`<name>.ca`, `<name>.com.br`). No sorting rule is
    ever offered or saved for a whole public domain, only for a sender."""
    found = _normal_domain(domain)
    return found in public_domains(cfg) or _in_family(found)


def offerable_link(link: Any) -> str | None:
    """The link a service gave for an item, when it is one the app opens: an `http` or `https` address with a host. Any
    other scheme, and a relative address, is never offered, so no screen can offer to open it. The link is otherwise
    returned unchanged."""
    return link if openable(link) else None


def offerable_domain(address: str, cfg: Any) -> str | None:
    """The sender's domain when a rule for the whole domain may be offered: None when the address has no domain or
    the domain is a public mail domain."""
    domain = domain_of(address)
    return None if not domain or is_public_domain(domain, cfg) else domain


def address_of(snapshot: Any, ws: Any = None) -> str:
    """The sender's address of a mail snapshot, lower case: from what the snapshot holds, else (with the workspace)
    from the head of its saved text; empty when none holds an address."""
    data = snapshot.data
    held = {"message": data.get("message"), "author": data.get("author")}
    address = sender_address(held)
    if address or ws is None or not data.get("content_hash"):
        return address
    path = ws.sources_dir / f"{data['content_hash']}.txt"
    return sender_address({**held, "now": path.read_text(encoding="utf-8")[:1000]}) if path.exists() else ""


def _mail_snapshot(tx: Any, snapshot_id: str) -> Any:
    snap = tx.get("snapshot", snapshot_id)
    if snap is None or not snap.data.get("message") or snap.data.get("deleted"):
        raise StoreError("That isn't a message the app is holding.")
    return snap


def requests_of(tx: Any, snap: Any) -> list[Any]:
    """The requests made for this mail item, oldest first."""
    pair = (snap.data["source"], snap.data["key"])
    return sorted(tx.requests_of_watched([pair]).get(pair, []), key=lambda r: str(r.data["created_at"]))


def by_person(mark: dict[str, Any]) -> bool:
    """Whether a set-aside mark is the person's own (set by hand), not the assistant's sorting or a rule's."""
    return mark.get("by") == "person" or mark.get("rule") == BY_PERSON


def is_set_aside(record: Any) -> bool:
    """Whether a request or snapshot is marked as set aside (by a rule or by the person, confirmed or not)."""
    return bool(record.data.get("set_aside"))


def in_folder(data: dict[str, Any]) -> bool:
    """Whether a snapshot's mail is in the Set aside folder: set aside, not yet confirmed, and neither deleted nor gone
    from its mailbox. The folder, Handled for you's Set aside list and Since yesterday all count this one set."""
    mark = data.get("set_aside")
    return bool(mark) and not data.get("gone") and not data.get("deleted") and not mark.get("confirmed_at")


def bring_in_note(view: Any, *, personal: bool, project: str | None = None) -> str:
    """What the person did when they brought a set-aside message in after all, in plain words, for the correction's
    record: marked as work (for a side, when they named one) or as personal. It states the act and never the reason
    the message was set aside, which is the app's own wording and no source for what is learned."""
    if personal:
        return "The person marked this message as personal."
    found = view.get("project", project) if project else None
    if found is not None and found.data.get("name"):
        return f"The person marked this message as work for {found.data['name']}."
    return "The person marked this message as work."


def learnable(view: Any, kind: str) -> list[Any]:
    """The requests or snapshots learning may read: every one of the kind not marked set aside. Learning reads these
    two kinds only through here, so mail set aside as not work is never taught from."""
    if kind not in ("request", "snapshot"):
        raise ValueError('learning reads "request" or "snapshot" records')
    return [r for r in view.list(kind) if not is_set_aside(r)]


def learnable_record(view: Any, kind: str, record_id: str) -> Any | None:
    """The request or snapshot with this id when learning may read it (it is there and not marked set aside), else
    none: `learnable` for one record, read without reading the rest."""
    if kind not in ("request", "snapshot"):
        raise ValueError('learning reads "request" or "snapshot" records')
    found = view.get(kind, record_id)
    return None if found is None or is_set_aside(found) else found


def set_aside_item(store: Any, snapshot_id: str, section: str, now: datetime | None = None) -> list[str]:
    """Set a mail item aside by hand (`_set_aside_in`) in a transaction of its own, recording no correction."""
    with store.transaction() as tx:
        return _set_aside_in(tx, snapshot_id, section, now)


def _set_aside_in(tx: Any, snapshot_id: str, section: str, now: datetime | None = None) -> list[str]:
    """Set a mail item aside by hand. A request for it that hasn't started (queued, or stopped for the person) is
    closed, remembering what it was so putting the item back restores it. The mark carries the time it was set aside,
    so the list that holds it keeps it from then. Returns the ids of the requests closed."""
    if section not in SECTIONS:
        raise StoreError("Choose personal, sales or notices.")
    reason = f"you set it aside as {SECTION_WORDS[section]}"
    closed_ids: list[str] = []
    snap = _mail_snapshot(tx, snapshot_id)
    mark = {
        "section": section,
        "rule": BY_PERSON,
        "reason": reason,
        "by": "person",
        "at": (now or datetime.now(UTC)).isoformat(),
    }
    tx.update("snapshot", snap.id, {"set_aside": mark, "closed_by": None}, _PM, read_version=snap.version)
    for req in requests_of(tx, snap):
        d = req.data
        if d.get("dismissed") or d.get("set_aside") or d.get("changeset"):
            continue
        if d["state"] not in ("queued", "needs_you", "failed"):
            continue
        closed = {**mark, "from_state": d["state"], "from_waiting": d.get("waiting")}
        tx.update(
            "request",
            req.id,
            {"state": "done", "waiting": f"Set aside: {reason}", "set_aside": closed},
            _PM,
            read_version=req.version,
        )
        closed_ids.append(req.id)
    return closed_ids


def set_aside_by_person(ws: Any, store: Any, cfg: Any, snapshot_id: str, section: str) -> None:
    """The person sets a mail item aside, and the correction it records, in one step. A message the assistant kept
    teaches the sorting one lesson."""
    from engine import sorting_lessons
    from engine.dispatcher import signal_in

    with store.transaction() as tx:
        start = tx.ledger_position()
        before = _mail_snapshot(tx, snapshot_id)
        kept_by_sorting = not before.data.get("set_aside") and section != "personal"
        closed = _set_aside_in(tx, snapshot_id, section)
        lesson = sorting_lessons.teach_in(ws, store, tx, cfg, snapshot_id, section) if kept_by_sorting else None
        note = section + (", with a sorting rule offered for the sender" if address_of(before, ws) else "")
        learned = [lesson] if lesson else None
        signal_in(tx, cfg, "set_aside", closed or [snapshot_id], note, learned=learned, from_entry=start)


def bring_in(
    ws: Any,
    store: Any,
    cfg: Any,
    snapshot_id: str,
    *,
    personal: bool = False,
    project: str | None = None,
    words: str = "",
    teach: bool = False,
    now: datetime | None = None,
) -> str | None:
    """Bring a set-aside message in after all, and the correction it records, in one step: it leaves the folder and
    the assistant reads it, filed under `project` when one is given, with the person's own `words` on why it matters.
    It leaves the folder only when it is with the assistant: one that can't be read raises `StoreError` with the reason
    and stays where it is, and one whose earlier reading recorded something stands, unless there are words to read it
    again with. With `teach`, mail the assistant's sorting (or a built-in rule) set aside teaches it one lesson, which
    is that correction's learning. Returns the request that waits."""
    from engine import sorting_lessons
    from engine.dispatcher import signal_in
    from engine.watch import handing_in

    with handing_in(ws, store, cfg, snapshot_id, now) as tx:
        start = tx.ledger_position()
        mark = _mail_snapshot(tx, snapshot_id).data.get("set_aside") or {}
        waiting = _brought_in(ws, store, tx, cfg, snapshot_id, words, now)
        req = tx.get("request", waiting) if waiting else None
        change = {
            **({"project": project} if project and req is not None and not req.data.get("project") else {}),
            **({"person_note": words} if words else {}),
        }
        if req is not None and change:
            tx.update("request", req.id, change, _PM, read_version=req.version)
        lesson = (
            sorting_lessons.teach_in(ws, store, tx, cfg, snapshot_id, "work")
            if teach and sorting_lessons.set_aside_by_sorting(mark)
            else None
        )
        note = bring_in_note(tx, personal=personal, project=project)
        learned = [lesson] if lesson else None
        signal_in(tx, cfg, "pulled_back", [waiting or snapshot_id], note, learned=learned, from_entry=start)
    return waiting


def take_back_bring_in(store: Any, snapshot_id: str) -> None:
    """Undo Bring it in: the message is back in the folder with the mark it had, what was queued for it is let go or
    put back, and the correction is taken back. Raises `StoreError` once the assistant has started on it."""
    with store.transaction() as tx:
        found = reversal.signal_of(tx, ("pulled_back",), "snapshot", _mail_snapshot(tx, snapshot_id).id)
        if found is None:
            raise StoreError(reversal.NOTHING)
        after = reversal.take_back_in(store, tx, found, _UNDO)
    after()


def _brought_in(
    ws: Any, store: Any, tx: Any, cfg: Any, snapshot_id: str, words: str, now: datetime | None
) -> str | None:
    """Take an item out of the folder and see that the assistant reads it. Returns the request that waits; None when an
    earlier reading recorded something and there are no new words, so that reading stands."""
    from engine.watch import hand_in_problem, hand_in_snapshot_in

    waiting, _any = _take_out(tx, snapshot_id, _PM)
    if waiting is not None:
        return waiting
    snap = _mail_snapshot(tx, snapshot_id)
    earlier = [r for r in requests_of(tx, snap) if not r.data.get("dismissed")]
    waiting = next((r.id for r in reversed(earlier) if r.data["state"] in _WAITING), None)
    if waiting is not None or (not words and any(_recorded(tx, r) for r in earlier)):
        return waiting
    if problem := hand_in_problem(ws, cfg, snap):
        raise StoreError(problem)
    return hand_in_snapshot_in(ws, store, tx, cfg, snapshot_id, now)


#: A request in one of these states is still to be read.
_WAITING = ("queued", "needs_you", "failed")


def _recorded(tx: Any, request: Any) -> bool:
    """Whether reading this request recorded something, or is doing so now."""
    if request.data["state"] == "running":
        return True
    made = tx.get("changeset", request.data["changeset"]) if request.data.get("changeset") else None
    return made is not None and bool(made.data["ops"])


def put_back(store: Any, snapshot_id: str) -> str | None:
    """Take a mail item out of the folder, handing nothing in. One the person set aside by hand goes back as it was,
    with its correction taken back. Any other goes back to where it was or is queued for the assistant. Returns the
    request that is waiting, or None."""
    with store.transaction() as tx:
        found = reversal.signal_of(tx, ("set_aside",), "snapshot", snapshot_id)
        if found is None:
            return _take_out(tx, snapshot_id, _PM)[0]
        after = reversal.take_back_in(store, tx, found, _UNDO)
    after()
    return None


def _take_out(tx: Any, snapshot_id: str, w: WriteContext) -> tuple[str | None, bool]:
    """Take a mail item out of the folder inside a transaction: its mark goes, and its request goes back to where it
    was or is queued for the assistant. Returns the request that is waiting (or None) and whether the item has any
    request that wasn't let go."""
    waiting = None
    snap = _mail_snapshot(tx, snapshot_id)
    if (snap.data.get("set_aside") or {}).get("confirmed_at"):
        raise StoreError("That was confirmed and is being deleted.")
    tx.update("snapshot", snap.id, {"set_aside": None, "closed_by": None}, w, read_version=snap.version)
    asides = [r for r in requests_of(tx, snap) if r.data.get("set_aside")]
    # A request that was let go leaves nothing waiting, so the item is handed in again.
    any_request = any(not r.data.get("dismissed") for r in requests_of(tx, snap))
    for req in asides:
        mark = req.data["set_aside"]
        if req is asides[-1] and mark.get("from_state"):
            changes: dict[str, Any] = {
                "state": mark["from_state"],
                "waiting": mark.get("from_waiting"),
                "set_aside": None,
            }
            waiting = req.id
        elif req is asides[-1]:
            changes = {"state": "queued", "waiting": "With the assistant, starting now", "set_aside": None}
            waiting = req.id
        else:
            changes = {"set_aside": None}
        tx.update("request", req.id, changes, w, read_version=req.version)
    return waiting, any_request


def restore_in(
    tx: Any, store: Any, ws: Any, cfg: Any, snapshot_id: str, w: WriteContext, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Bring a set-aside item back as part of a change the caller holds open: it leaves the folder and the assistant
    reads it (a request that was waiting goes back, an item never handed in is handed in). Returns the records
    touched. Undo reverts the writes with the rest of the change."""
    from engine.watch import hand_in_snapshot_in

    waiting, any_request = _take_out(tx, snapshot_id, w)
    if waiting is None and not any_request and hand_in_snapshot_in(ws, store, tx, cfg, snapshot_id, now, w) is None:
        raise StoreError(said("routes.this_message_isnt_kept_so_cant_be_read"))
    return [{"kind": "snapshot", "id": snapshot_id}]


def restore_problem(view: Any, snapshot_id: str) -> str | None:
    """Why a mail item can't be brought back, or None: it is a message the app holds, in the Set aside folder, and not
    yet confirmed as rightly set aside."""
    snap = view.get("snapshot", snapshot_id)
    if snap is None or not snap.data.get("message") or snap.data.get("deleted"):
        return f"{snapshot_id} isn't a message the app is holding"
    mark = snap.data.get("set_aside")
    if not mark:
        return f"{snapshot_id} isn't set aside"
    if mark.get("confirmed_at"):
        return f"{snapshot_id} was confirmed as rightly set aside and is being deleted"
    return None


def confirm_items(store: Any, snapshot_ids: list[str], now: datetime | None = None) -> list[Any]:
    """Confirm these set-aside items were rightly set aside: they leave the folder and are deleted from the app once
    `watch.set_aside_keep_seconds` has passed. Returns the snapshots confirmed."""
    now = now or datetime.now(UTC)
    done = []
    with store.transaction() as tx:
        for snapshot_id in snapshot_ids:
            snap = _mail_snapshot(tx, snapshot_id)
            mark = snap.data.get("set_aside")
            if not mark:
                raise StoreError("That isn't set aside.")
            if mark.get("confirmed_at"):
                continue
            tx.update(
                "snapshot",
                snap.id,
                {"set_aside": {**mark, "confirmed_at": now.isoformat()}},
                _CONFIRM,
                read_version=snap.version,
            )
            done.append(snap)
    return done


def unconfirm_items(store: Any, snapshot_ids: list[str]) -> int:
    """Undo a confirmation while the copy is still held. Raises StoreError when it has been deleted already."""
    brought_back = 0
    with store.transaction() as tx:
        for snapshot_id in snapshot_ids:
            snap = tx.get("snapshot", snapshot_id)
            if snap is None:
                raise StoreError("That message isn't here any more.")
            if snap.data.get("deleted"):
                raise StoreError("That message was deleted from the app after its undo time.")
            mark = dict(snap.data.get("set_aside") or {})
            if not mark.pop("confirmed_at", None):
                continue
            tx.update("snapshot", snap.id, {"set_aside": mark}, _CONFIRM, read_version=snap.version)
            brought_back += 1
    return brought_back


def handled_at(data: dict[str, Any]) -> Any:
    """When a set-aside mail was set aside: the mark's own time (set by hand), else when the app first saw it."""
    return (data.get("set_aside") or {}).get("at") or data.get("seen_at")


def aged_out(data: dict[str, Any], cfg: Any, now: datetime) -> bool:
    """Whether a set-aside mail has been listed for `watch.handled_keep_days`. A time that can't be read never ages it
    out, so nothing is deleted for want of a date."""
    try:
        at = datetime.fromisoformat(str(handled_at(data)))
    except ValueError:
        return False
    return (at if at.tzinfo else at.replace(tzinfo=UTC)) < now - timedelta(days=cfg.watch.handled_keep_days)


def _recorded_something(view: Any, snaps: list[Any]) -> set[str]:
    """Of these mail items, the ones the assistant read and recorded something from: what it recorded still cites their
    text, so their copy stays."""
    pairs = {(s.data["source"], s.data["key"]) for s in snaps}
    nothing = view.changesets_without_ops()
    made = {
        pair
        for pair, requests in view.requests_of_watched(pairs).items()
        if any(r.data.get("changeset") and r.data["changeset"] not in nothing for r in requests)
    }
    return {s.id for s in snaps if (s.data["source"], s.data["key"]) in made}


def purge_due(ws: Any, store: Any, cfg: Any, now: datetime | None = None) -> int:
    """Delete the content of every confirmed item whose undo time has passed, and of mail nobody confirmed that has left
    the list with its days (the oldest `AGED_AT_ONCE` of them; the next pass takes more). Returns how many were
    deleted."""
    now = now or datetime.now(UTC)
    wait = timedelta(seconds=cfg.watch.set_aside_keep_seconds)
    due, aged = [], []
    view = store.read()
    for snap in view.marked("snapshot", "set_aside"):
        if snap.data.get("deleted") or not snap.data.get("message"):
            continue
        confirmed = (snap.data.get("set_aside") or {}).get("confirmed_at")
        if confirmed and datetime.fromisoformat(confirmed) + wait <= now:
            due.append(snap.id)
        elif not confirmed and aged_out(snap.data, cfg, now):
            aged.append(snap)
    if aged:
        kept = _recorded_something(view, aged)
        aged = [snap for snap in aged if snap.id not in kept][:AGED_AT_ONCE]
    removed = purge(ws, store, due) if due else 0
    return removed + (purge(ws, store, [snap.id for snap in aged], aged=now) if aged else 0)


def purge(ws: Any, store: Any, snapshot_ids: list[str], *, aged: datetime | None = None) -> int:
    """Delete these mail items' content from the app: the snapshot keeps only a marker (its source and key, the
    sender's address, the date, the section and the rule), the saved source records and the requests set aside with
    it lose their text, their saved text files go unless something else holds the same text, and the ledger gives up
    the earlier values of the fields that held it. With `aged` (now), nobody confirmed it: it is the app's own write and
    the marker says when it aged out. The mailbox is untouched."""
    with store.transaction() as tx:
        removed, hashes, redact = purge_snapshots(
            tx, ws.sources_dir, snapshot_ids, _AGED if aged else _DELETE, aged=aged
        )
        for kind, record_id, fields in redact:
            tx.redact_ledger(kind, record_id, fields)
        still_held = {row[1] for kind in ("snapshot", "source") for row in tx.project(kind, ("content_hash",))}
        gone_texts = hashes - still_held
    for digest in gone_texts:
        path = ws.sources_dir / f"{digest}.txt"
        if path.exists():
            path.unlink()
    if removed:
        refresh_export(ws, store)
    return removed


def purge_snapshots(
    tx: Any,
    sources_dir: Path,
    snapshot_ids: list[str],
    w: WriteContext,
    *,
    keep_sender: bool = True,
    aged: datetime | None = None,
) -> tuple[int, set[str], list[tuple[str, str, list[str]]]]:
    """The part of a purge that writes records, inside the caller's transaction: each mail snapshot keeps only its
    marker (the sender's address too, unless `keep_sender` is false), the saved source records and the requests set
    aside with it lose their text. Returns how many snapshots were purged, the hashes of the text files they held and
    the (kind, id, fields) whose earlier values the ledger must give up; the caller does that and deletes the files."""
    removed = 0
    hashes: set[str] = set()
    redact: list[tuple[str, str, list[str]]] = []
    where = _Dirs(sources_dir)
    for snapshot_id in snapshot_ids:
        snap = tx.get("snapshot", snapshot_id)
        if snap is None or snap.data.get("deleted") or not snap.data.get("message"):
            continue
        data = snap.data
        if data.get("content_hash"):
            hashes.add(data["content_hash"])
        mark = data.get("set_aside") or {}
        message = data["message"]
        sender = address_of(snap, where) or None if keep_sender else None
        tx.update(
            "snapshot",
            snap.id,
            {
                "title": "",
                "author": None,
                "link": None,
                "content_hash": "",
                "closed_by": None,
                "deleted": True,
                "message": {"sender": sender, "received": message.get("received")},
                "set_aside": {
                    "section": mark.get("section", ""),
                    "rule": mark.get("rule", ""),
                    **({"aged_out_at": aged.isoformat()} if aged else {}),
                },
            },
            w,
            read_version=snap.version,
        )
        redact.append(("snapshot", snap.id, _SNAPSHOT_FIELDS))
        for req in requests_of(tx, snap):
            source = tx.get("source", req.data["source"]) if req.data.get("source") else None
            if source is not None and source.data.get("content_hash"):
                hashes.add(source.data["content_hash"])
                tx.update(
                    "source",
                    source.id,
                    {"title": "", "content_hash": "", "url": None, "watched": None},
                    w,
                    read_version=source.version,
                )
                redact.append(("source", source.id, _SOURCE_FIELDS))
            if req.data.get("set_aside") and not req.data.get("changeset"):
                tx.update(
                    "request",
                    req.id,
                    {
                        "waiting": "Set aside and deleted",
                        "set_aside": {"section": mark.get("section", "")},
                        "stopped_answer": None,
                    },
                    w,
                    read_version=req.version,
                )
                redact.append(("request", req.id, ["stopped_answer"]))
        removed += 1
    return removed, hashes, redact


class _Dirs:
    """What `address_of` reads of a workspace: where the saved texts are."""

    def __init__(self, sources_dir: Path) -> None:
        self.sources_dir = sources_dir


def refresh_export(ws: Any, store: Any) -> None:
    """Write the readable export again when the workspace keeps one, so it doesn't hold the deleted text."""
    from engine.storage.export import export_data

    if any(ws.data_dir.glob("*.json")):
        export_data(store, ws.data_dir)


def folder(ws: Any, store: Any, cfg: Any) -> list[dict[str, Any]]:
    """The items in the Set aside folder, newest first: those set aside and not yet confirmed."""
    labels = {s.id: s.label or s.id for s in cfg.watch.sources}
    rows = []
    for snap in store.read().marked("snapshot", "set_aside"):
        data = snap.data
        if not in_folder(data):
            continue
        mark = data["set_aside"]
        address = address_of(snap, ws)
        message = data["message"]
        rows.append(
            {
                "id": snap.id,
                "version": snap.version,
                "section": mark["section"],
                "title": data["title"],
                "sender": message.get("sender"),
                "source": labels.get(data["source"], data["source"]),
                "received": message.get("received"),
                "reason": mark["reason"],
                "link": offerable_link(data.get("link")),
                "address": address,
                "domain": offerable_domain(address, cfg),
            }
        )
    rows.sort(key=lambda r: str(r["received"] or ""), reverse=True)
    return rows


def deleted_count(store: Any) -> int:
    return sum(1 for s in store.read().list("snapshot") if s.data.get("deleted"))
