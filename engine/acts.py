"""The outward act (design 6.12): its fingerprint, the recipients called out, and what each act op does.

An act is one record (`act`) for everything the app does outside the workspace on the person's behalf. The person's
yes covers a **fingerprint**: a hash of the channel, the target as it resolves now (each recipient's current address,
not only their id), the content parts and the template the content was rendered from, with the version that template
has now. `fingerprint` recomputes it from the act and the workspace as they are; any difference from the one the yes
recorded means the yes no longer covers this act.

Every change of state is an op the applier checks and writes to the ledger. The person's ops are `act.draft` (also the
assistant's and an add-on's, which wait for the person), `act.edit`, `act.approve`, `act.withdraw`, `act.confirm_sent`,
`act.resend` and `act.undo`; the publisher's own are `act.sending`, `act.sent`, `act.failed`, `act.uncertain`,
`act.stale`, `act.reopen`, `act.undone` and `act.undo_failed` (`engine/publisher.py`). Nothing here calls a channel.

An act says what it does (`action`), what it is about (`about`: saved messages, or a calendar entry) and which account
carries it. The yes covers the action, each thing it is about with the service's own id as it resolves now, the event
fields and the account.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from engine import (
    act_accounts,
    act_codes,
    act_sides,
    act_twins,
    audience,
    notice_template,
    outward,
    reminder_content,
    reminder_template,
    standing_yes,
)
from engine.channels import COPY, OutgoingAbout, OutgoingAct, OutgoingRecipient, message_id_in
from engine.cleaning import normalize
from engine.contacts import reach_lists
from engine.ops import (
    ACT_ACTIONS,
    ACT_REPLY_ACTIONS,
    ACT_UNDOABLE,
    ActAllowSidesOp,
    ActApproveOp,
    ActConfirmSentOp,
    ActDraftOp,
    ActEditOp,
    ActFailedOp,
    ActPassedOverOp,
    ActRecipientIn,
    ActReminderUndoOp,
    ActReminderWithdrawnOp,
    ActReopenOp,
    ActResendOp,
    ActSendingOp,
    ActSentOp,
    ActStaleOp,
    ActUncertainOp,
    ActUndoFailedOp,
    ActUndoneOp,
    ActUndoOp,
    ActWithdrawOp,
    OpModel,
)
from engine.sides import words_sheet
from engine.storage import StoreError, WriteContext
from engine.storage.store import Tx

#: The states an act can be in (design 6.12).
STATES = ("draft", "approved", "sending", "sent", "failed", "uncertain", "stale", "withdrawn", "undone")
#: The states in which the week's message still waits: for the person's yes, to go out, or for a look.
WEEK_WAITING = ("draft", "approved", "sending", "stale", "failed", "uncertain")
#: Where a person's edit, a take-back or a new yes may start from.
EDITABLE = ("draft", "approved", "stale", "failed")
#: The event fields of a target, kept in the fingerprint when set.
EVENT_FIELDS = ("start", "end", "title", "alarm_minutes", "answer", "proposed_start", "proposed_end", "label")
APPROVABLE = ("draft", "stale", "failed")
#: What a callout says about a recipient, in the order they are listed.
CALLOUT_REASONS = ("new", "outside", "untrusted", "flagged", "limited")
LEVELS = ("open", "internal", "restricted")


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def recipient_key(person: str | None, address: str) -> str:
    """What a recipient is called when the person acknowledges them: the person's id, else the lowercased address."""
    return person or address.strip().lower()


def current_address(view: Any, recipient: Mapping[str, Any]) -> str:
    """The address a recipient resolves to now: a known person's record is read again for the way of reaching them the
    act used, so an address that moved (one they no longer hold) is a different one; anyone else keeps the address the
    act holds. Lowercased."""
    person = recipient.get("person")
    if person:
        found = view.get("person", person)
        kind = recipient.get("kind")
        if found is None:
            return ""
        if kind:
            values = reach_lists(found.data.get("how_to_reach")).get(kind, [])
            written = str(recipient.get("address", "")).strip().lower()
            # An address the person still holds for that way of reaching them is not a moved one, whichever it is.
            return written if written in {v.lower() for v in values} else (values[0].lower() if values else "")
        if not recipient.get("address"):
            # Nothing was on file when it was drafted: the one added since, an email address before the others.
            reach = reach_lists(found.data.get("how_to_reach"))
            now = next((k for k in reach if "mail" in k.casefold()), next(iter(reach), None))
            return reach[now][0].strip().lower() if now else ""
    return str(recipient.get("address", "")).strip().lower()


def channel_of(plugins: Any, name: str) -> Any:
    """The registered channel of that name (the core's or a running plugin's), or None."""
    return plugins.channels().get(name)


def template_version_now(plugins: Any, data: Mapping[str, Any]) -> str | None:
    """The version the act's template has now: the core's reminder template's own (the workspace's copy if it has one),
    else as its channel says; None when the act has no template or the channel can't say."""
    template = data.get("template")
    if template and template["name"] == reminder_template.NAME:
        return reminder_template.version(reminder_content.root_of(plugins.store))
    if template and template["name"] == notice_template.NAME:
        return notice_template.version(reminder_content.root_of(plugins.store))
    channel = channel_of(plugins, data["channel"])
    if not template or channel is None or channel.template_version is None:
        return None
    return channel.template_version(template["name"])


def occurrence_of(key: Any) -> tuple[str, str | None]:
    """A calendar entry's key split into the series' id and the original start of the one date it stands for. A
    repeating series keeps each date under `<id>#<original start>`, the start as a date or a date-time; any other
    key is a whole entry or series, with no date."""
    text = str(key or "")
    head, sep, tail = text.rpartition("#")
    if sep and head:
        for parse in (date.fromisoformat, datetime.fromisoformat):
            try:
                parse(tail)
            except ValueError:
                continue
            return head, tail
    return text, None


def service_ref(view: Any, record_id: str) -> dict[str, Any]:
    """What a record an act is about is to the service, as it resolves now: a saved message's service id (the key the
    watched source gave it, a Message-ID for a plain mailbox) and a calendar entry's UID (its source key), with the
    entry's time, state and revision number (where its source gave one), which move when its organizer changes it. A
    calendar entry that is one date of a repeating series gives the series' id as its UID and that date's original
    start as its `occurrence`. A record that is gone says so."""
    found = view.get("source", record_id)
    if found is not None:
        watched = found.data.get("watched") or {}
        return {"id": record_id, "service_id": watched.get("key"), "source": watched.get("source")}
    entry = view.get("event", record_id)
    if entry is not None:
        data = entry.data
        uid, occurrence = occurrence_of(data.get("key"))
        found = {
            "id": record_id,
            "service_id": data.get("key"),
            "uid": uid,
            "sequence": data.get("sequence"),
            "start": data.get("start"),
            "end": data.get("end"),
            "cancelled": bool(data.get("cancelled")),
        }
        if occurrence is not None:
            found["occurrence"] = occurrence
        return found
    return {"id": record_id, "missing": True}


def about_refs(view: Any, data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The records the act is about, each as it resolves now. A reply, a reply to all or a forward is about the saved
    message it answers."""
    ids = list(data["target"].get("about") or [])
    if data.get("in_reply_to") and what(data) in ACT_REPLY_ACTIONS:
        ids.append(data["in_reply_to"])
    return [service_ref(view, rid) for rid in ids]


def what(data: Mapping[str, Any]) -> str:
    """The action an act does: the one it names, else the first of its kind's (an act made before acts named one)."""
    target = data["target"]
    return target.get("action") or ACT_ACTIONS[target["kind"]][0]


def binding_now(view: Any, plugins: Any, data: Mapping[str, Any]) -> dict[str, str] | None:
    """What the act's account resolves to now, as its channel says (which mailbox it signs in to, the address it sends
    from, the folder a move ends in); None for an act with no account, or a channel whose account id says it all."""
    channel = channel_of(plugins, data["channel"])
    if channel is None or channel.binding is None or not data.get("account"):
        return None
    found = channel.binding(outgoing(view, "", data))
    return {str(k): str(v) for k, v in found.items()} if found is not None else None


def components(
    view: Any, data: Mapping[str, Any], template_now: str | None, binding: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The parts of the fingerprint, each hashed on its own, so a difference can say what changed. What an act did not
    use before acts named an action, their things, an event or an account adds nothing, so an older yes still holds.
    `binding` is what the account resolves to now (`binding_now`): the account part covers it with the account's id,
    so the same id pointed at another mailbox is a different account to the yes."""
    target = data["target"]
    resolved: dict[str, Any] = {
        "kind": target["kind"],
        "recipients": [
            {
                "key": recipient_key(r.get("person"), r["address"]),
                "role": r["role"],
                "address": current_address(view, r),
            }
            for r in target.get("recipients") or []
        ],
        "calendar": target.get("calendar"),
        "when": target.get("when"),
        "folder": target.get("folder"),
    }
    if target.get("action") and target["action"] != ACT_ACTIONS[target["kind"]][0]:
        resolved["action"] = target["action"]
    for name in EVENT_FIELDS:
        if target.get(name) is not None:
            resolved[name] = target[name]
    template = data.get("template")
    parts = {
        "channel": _hash(data["channel"]),
        "target": _hash(resolved),
        "content": _hash(dict(data.get("parts") or {})),
        "template": _hash(None if not template else {**template, "now": template_now}),
    }
    if target.get("about"):
        parts["about"] = _hash(about_refs(view, data))
    if data.get("account"):
        account = data["account"].lower()
        parts["account"] = _hash(account if binding is None else {"id": account, "binding": dict(binding)})
    if (sides_part := act_sides.part_of(data, act_sides.base_of(parts))) is not None:
        parts[act_sides.PART] = sides_part
    return parts


def fingerprint(
    view: Any, data: Mapping[str, Any], template_now: str | None = None, binding: Mapping[str, str] | None = None
) -> str:
    """The stable hash the person's yes covers, from the act and the workspace as it is now."""
    return _hash(components(view, data, template_now, binding))


def current_fingerprint(view: Any, plugins: Any, data: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
    """The fingerprint of an act now, with its parts, reading the template's version and what the account resolves to
    from its channel."""
    parts = components(view, data, template_version_now(plugins, data), binding_now(view, plugins, data))
    return _hash(parts), parts


def what_changed(covered: Mapping[str, str], now: Mapping[str, str]) -> list[str]:
    """Which parts of what the yes covered are different now (`channel`, `target`, `about`, `account`, `content`,
    `template`, `sides`)."""
    names = ("channel", "target", "about", "account", "content", "template", act_sides.PART)
    return [name for name in names if covered.get(name) != now.get(name)]


def shown(
    view: Any, data: Mapping[str, Any], template_now: str | None = None, binding: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """The act as the person saw it when they said yes, in plain values: the content by part, each recipient's address
    as it resolved, the other target fields, the things it is about as they stood, the template and its version, the
    account, what it resolved to and the channel. Kept on the yes so an act that went stale can say what is different
    now; the fingerprint is what decides, this is only for showing."""
    target = data["target"]
    template = data.get("template")
    fields = {
        name: str(target[name])
        for name in ("action", "calendar", "when", "folder", *EVENT_FIELDS)
        if target.get(name) not in (None, "")
    }
    about: dict[str, dict[str, str]] = {}
    for ref in about_refs(view, data):
        if ref.get("missing"):
            text = "missing"
        elif "uid" in ref:
            text = f"{ref.get('start') or ''} - {ref.get('end') or ''}" + (
                " (cancelled)" if ref.get("cancelled") else ""
            )
            if ref.get("sequence") is not None:
                text += " " + words_sheet()["act.about.revision"].format(number=ref["sequence"])
        else:
            text = str(ref.get("service_id") or "")
        found = view.get("source", ref["id"]) or view.get("event", ref["id"])
        about[ref["id"]] = {"title": (found.data.get("title") or "") if found is not None else "", "text": text}
    return {
        "channel": data["channel"],
        "account": data.get("account"),
        "binding": dict(binding) if binding is not None else None,
        "parts": dict(data.get("parts") or {}),
        "recipients": [
            {"role": r["role"], "address": current_address(view, r)} for r in target.get("recipients") or []
        ],
        "target": fields,
        "about": about,
        "template": None if not template else f"{template['name']} {template_now or template['version']}",
    }


def current_shown(view: Any, plugins: Any, data: Mapping[str, Any]) -> dict[str, Any]:
    """`shown` for an act now, with the template at the version its channel has now and the account as it resolves."""
    return shown(view, data, template_version_now(plugins, data), binding_now(view, plugins, data))


@dataclass(frozen=True)
class Difference:
    """One thing that is different now from what the yes covered: the part of the yes it belongs to (`content`,
    `target`, `about`, `account`, `channel`, `template`), the field within it (a content part's name, `to`, `cc`, a
    target field, an id for a thing the act is about, or for an account that resolves differently the name its channel
    gives what moved), what it was and what it is, as plain text."""

    part: str
    field: str
    before: str | None
    after: str | None
    name: str | None = None


def _addresses(recipients: list[Mapping[str, Any]], role: str) -> str | None:
    found = [r["address"] for r in recipients if r["role"] == role]
    return ", ".join(found) if found else None


def differences(before: Mapping[str, Any], now: Mapping[str, Any]) -> list[Difference]:
    """What changed between the content and target a yes was given on and the act now, one entry per field, in the
    order of the yes's parts. Text is compared as it is, so a changed word shows as that part's before and after."""
    found: list[Difference] = []
    for name in sorted(set(before["parts"]) | set(now["parts"])):
        old, new = before["parts"].get(name), now["parts"].get(name)
        if old != new:
            found.append(Difference("content", name, old, new))
    for role in ("to", "cc"):
        old, new = _addresses(before["recipients"], role), _addresses(now["recipients"], role)
        if old != new:
            found.append(Difference("target", role, old, new))
    for name in sorted(set(before["target"]) | set(now["target"])):
        old, new = before["target"].get(name), now["target"].get(name)
        if old != new:
            found.append(Difference("target", name, old, new))
    for rid in sorted(set(before["about"]) | set(now["about"])):
        old, new = before["about"].get(rid), now["about"].get(rid)
        if old != new:
            title = (new or old or {}).get("title") or None
            found.append(Difference("about", rid, old and old["text"], new and new["text"], title))
    for key in ("account", "channel", "template"):
        if before.get(key) != now.get(key):
            found.append(Difference(key, key, before.get(key), now.get(key)))
    # The same account pointed somewhere else: each value that moved, as the channel names it.
    old_binding, new_binding = before.get("binding") or {}, now.get("binding") or {}
    if before.get("binding") is not None:
        for name in sorted(set(old_binding) | set(new_binding)):
            if old_binding.get(name) != new_binding.get(name):
                found.append(Difference("account", name, old_binding.get(name), new_binding.get(name)))
    return found


@dataclass(frozen=True)
class Callout:
    """A recipient the person must look at before their yes, with why: `new` (never written to before), `outside` (not
    one of the workspace's people), `untrusted` (taken from outside text), `flagged` (whoever made the act asked) or
    `limited` (the act may say something from a message that wasn't meant for them)."""

    key: str
    person: str | None
    address: str
    reasons: tuple[str, ...]


def written_to(view: Any) -> dict[str, frozenset[str]]:
    """Everyone the person has written to before, by recipient key: the ids of the acts that went out to them, and of
    the messages to them the person copied. Read once for a read scope, whoever is asked about."""

    def read() -> dict[str, frozenset[str]]:
        found: dict[str, set[str]] = {}
        for act_id, recipients in view.sent_recipients():
            for r in recipients:
                found.setdefault(recipient_key(r.get("person"), r["address"]), set()).add(act_id)
        for copy_id, person in view.project("copy", ("person",)):
            if person:
                found.setdefault(person, set()).add(copy_id)
        return {key: frozenset(ids) for key, ids in found.items()}

    return view.derived("written to", read)


def callouts(
    view: Any,
    pm: str | None,
    data: Mapping[str, Any],
    *,
    act_id: str | None = None,
    limited: Mapping[str, str] | None = None,
) -> list[Callout]:
    """Each recipient of the act the person must acknowledge: new, outside the workspace's people, taken from untrusted
    text, flagged by whoever made the act, or outside the limit of something it uses (`limited`, from
    `limited_recipients`). The person themselves is never called out."""
    found: list[Callout] = []
    recipients = [r for r in data["target"].get("recipients") or [] if r.get("person") is None or r["person"] != pm]
    before = written_to(view) if recipients else {}
    for r in recipients:
        person = r.get("person")
        key = recipient_key(person, r["address"])
        why = {
            "new": not before.get(key, frozenset()) - {act_id},
            "outside": person is None,
            "untrusted": bool(r.get("from_text")),
            "flagged": bool(r.get("called_out")),
            "limited": key in (limited or {}),
        }
        reasons = tuple(name for name in CALLOUT_REASONS if why[name])
        if reasons:
            found.append(Callout(key, person, current_address(view, r), reasons))
    return found


def outgoing(view: Any, act_id: str, data: Mapping[str, Any]) -> OutgoingAct:
    """What the channel is handed: the act's exact content with each recipient's address as it resolves now, and each
    thing it is about with the service's id as it resolves now."""
    target = data["target"]
    template = data.get("template")
    return OutgoingAct(
        id=act_id,
        kind=target["kind"],
        parts=dict(data.get("parts") or {}),
        recipients=tuple(
            OutgoingRecipient(address=current_address(view, r), role=r["role"], person=r.get("person"))
            for r in target.get("recipients") or []
        ),
        calendar=target.get("calendar"),
        when=target.get("when"),
        folder=target.get("folder"),
        template=(template["name"], template["version"]) if template else None,
        action=what(data),
        about=tuple(
            OutgoingAbout(
                id=ref["id"],
                service_id=ref.get("service_id"),
                uid=ref.get("uid"),
                sequence=ref.get("sequence"),
                occurrence=ref.get("occurrence"),
                **_thread_of(view, ref, data),
            )
            for ref in about_refs(view, data)
        ),
        account=data.get("account"),
        label=target.get("label"),
        start=target.get("start"),
        end=target.get("end"),
        title=target.get("title"),
        alarm_minutes=target.get("alarm_minutes"),
        answer=target.get("answer"),
        proposed_start=target.get("proposed_start"),
        proposed_end=target.get("proposed_end"),
        did=data.get("did"),
    )


def _thread_of(view: Any, ref: Mapping[str, Any], data: Mapping[str, Any]) -> dict[str, Any]:
    """Where a message being answered sits in its thread, as its mail was read: its own Message-ID and those before it.
    Nothing when the source gave none. It isn't part of what a yes covers: it says where the reply is filed, and the
    message it answers is covered by its id."""
    if what(data) not in ACT_REPLY_ACTIONS or not ref.get("source") or not ref.get("service_id"):
        return {}
    read = next(iter(view.find("snapshot", {"source": ref["source"], "key": ref["service_id"]})), None)
    message = (read.data.get("message") or {}) if read is not None else {}
    before = [i for i in map(message_id_in, message.get("references") or []) if i]
    return {"message_id": message_id_in(message.get("message_id")), "references": tuple(dict.fromkeys(before))}


def accounts_for(store: Any, cfg: Any, data: Mapping[str, Any]) -> list[act_accounts.AccountInfo]:
    """The accounts a message can be sent from after the person's yes: acting is on for the account and a channel does
    what the act does through it. A reply or a forward names a message its service has to find, so a signed-in account
    is offered only when the message came in on it; a plain mailbox writes the mail itself, so any of them is."""
    if data["target"]["kind"] != "message":
        return []
    action = what(data)
    came_in = (
        act_accounts.of_record(store.read(), store, cfg, data["in_reply_to"])
        if action in ACT_REPLY_ACTIONS and data.get("in_reply_to")
        else None
    )

    def can(account: str) -> bool:
        signed_in = act_accounts.kind_of(account) != act_accounts.MAILBOX
        if action in ACT_REPLY_ACTIONS and signed_in and not act_accounts.same(came_in or "", account):
            return False
        carrier = act_accounts.serving(store.plugins, account, "message", action)
        return carrier is not None and carrier[1].takes("message", action)

    return [a for a in act_accounts.known(store, cfg) if a.acting and can(a.id)]


def _target_name(view: Any, data: Mapping[str, Any]) -> str:
    target = data["target"]
    if target["kind"] == "file":
        return str(target.get("folder") or "")
    if target["kind"] == "mailbox":
        return ""
    if target["kind"] == "calendar" and not target.get("recipients"):
        return str(target.get("title") or target.get("calendar") or "")
    names = []
    for r in target.get("recipients") or []:
        found = view.get("person", r["person"]) if r.get("person") else None
        names.append(found.data["full_name"] if found is not None else r["address"])
    return ", ".join(names)


#: The message actions that go out as a mail with a subject line.
SUBJECT_ACTIONS = ("send", "reply", "reply_all", "forward")


#: Characters that draw nothing though they are not spaces (a Braille blank, Hangul fillers).
_BLANK_MARKS = frozenset("\u2800\u3164\u115f\u1160\uffa0\u180e")


def has_text(value: Any) -> bool:
    """Whether `value` has anything a reader sees: not only spaces, control or format characters (zero-width marks,
    joiners, direction marks), combining and variation marks (they draw nothing on their own) or blank-looking marks."""
    return any(
        not (c.isspace() or unicodedata.category(c) in ("Cf", "Cc", "Zs", "Zl", "Zp", "Mn", "Me") or c in _BLANK_MARKS)
        for c in str(value or "")
    )


def subject_problem(data: Mapping[str, Any]) -> str | None:
    """Why a message can't be approved yet: it has no subject, and a subject the person never saw is never added at
    send. None for anything else, and for a message that has one."""
    target = data.get("target") or {}
    if target.get("kind") != "message" or what(data) not in SUBJECT_ACTIONS:
        return None
    if has_text((data.get("parts") or {}).get("subject")):
        return None
    return "this message has no subject: write one in the draft before approving it"


#: What a mail carries besides the address: a forward carries the message it passes on too.
MESSAGE_PARTS = ("subject", "body")
QUOTED = "quoted"


def _sent_parts(action: str) -> tuple[str, ...]:
    return (*MESSAGE_PARTS, QUOTED) if action == "forward" else MESSAGE_PARTS


def content_problem(channel: Any, action: str, parts: Mapping[str, Any]) -> str | None:
    """Why a message's content can't be what goes out, or None: a part the mail wouldn't carry, which the card would
    show and nobody would get, or no words at all. A message the person copies carries every part it has."""
    said = {name for name, text in parts.items() if has_text(text)}
    unsent = sorted(said - set(_sent_parts(action)))
    copied = channel is None or channel.manual
    if unsent and not copied:
        return f"“{unsent[0]}” isn't a part of a message that would be sent: put those words in its text"
    if not said - {"subject"}:
        return "this message says nothing yet: write its text first"
    return None


def saved_content_problem(plugins: Any, data: Mapping[str, Any]) -> str | None:
    """`content_problem` for an act as it is saved; None for anything that isn't a message."""
    if (data.get("target") or {}).get("kind") != "message":
        return None
    return content_problem(channel_of(plugins, data["channel"]), what(data), data.get("parts") or {})


def part_labels(view: Any, cfg: Any, data: Mapping[str, Any]) -> dict[str, str]:
    """Where each part of the act sits, in the words the name check says it in ("the message to Ana"); with more than
    one part, each is named after the place."""
    where = cfg.language.messages.withheld_where.format(name=_target_name(view, data))
    # What an event is called and where a file is written are read by others as much as the parts are.
    target = data.get("target") or {}
    named = {"calendar": "title", "file": "folder"}.get(target.get("kind"), "")
    # A forward's quoted original is the other person's text as it was received, not words the assistant wrote.
    parts = {
        **{k: v for k, v in (data.get("parts") or {}).items() if k != QUOTED},
        **({named: str(target[named])} if named and target.get(named) else {}),
    }
    return {(f"{where} ({name})" if len(parts) > 1 else where): text for name, text in parts.items()}


def recipient_names(view: Any, data: Mapping[str, Any]) -> list[str]:
    """What the act's recipients are called, for telling them from the assistant: a known person's name, and for an
    address alone the words of its local part."""
    names: list[str] = []
    for r in (data.get("target") or {}).get("recipients") or []:
        found = view.get("person", r["person"]) if r.get("person") else None
        if found is not None:
            names.append(str(found.data.get("full_name") or ""))
        local = str(r.get("address") or "").partition("@")[0]
        names.extend(word for word in re.split(r"[._+\-]+", local) if word)
        names.append(local)
    return names


def name_problem(view: Any, cfg: Any, data: Mapping[str, Any]) -> str | None:
    """Why the act's content isn't offered or sent: a part credits the assistant. None when it is clean."""
    return outward.outgoing_problem(view, cfg, part_labels(view, cfg, data), recipient_names(view, data))


def credited_name(view: Any, cfg: Any, data: Mapping[str, Any]) -> str | None:
    """The name the act's content credits as the assistant, when it holds one that isn't someone's."""
    names = recipient_names(view, data)
    return next(
        (
            found
            for text in part_labels(view, cfg, data).values()
            if (found := outward.crediting_name(view, cfg, text, names))
        ),
        None,
    )


def name_mention(view: Any, cfg: Any, data: Mapping[str, Any]) -> str | None:
    """A warning for the act's content when a part mentions a name the assistant goes by without attributing
    anything to it; the content can still be sent. None when there is nothing to say."""
    return outward.outgoing_mention(view, cfg, part_labels(view, cfg, data))


def highest(levels: list[str | None]) -> str:
    """The most sensitive of some data levels; internal when there are none."""
    known = [lv for lv in levels if lv in LEVELS]
    return max(known, key=LEVELS.index) if known else "internal"


def sensitivity_of(view: Any, sources: list[str]) -> str:
    """The act's data level: the highest level of the saved inputs it draws on."""
    found = (view.get("source", s) for s in sources)
    return highest(["internal", *(r.data.get("sensitivity") for r in found if r is not None)])


def route(
    tx: Any,
    ctx: Any,
    channel_name: str,
    kind: str,
    action: str,
    account: str | None,
    *,
    about: list[str],
    in_reply_to: str | None,
) -> tuple[str, str | None, str | None]:
    """The channel and account an act goes through: the channel the draft names (or, for an edit, the one it first
    named), the account (named, or the one the message or invitation came in on, or the one last picked) and, when
    acting is off for that account, Copy instead. Returns (channel, intended channel or None, account). Raises
    StoreError
    with the reason when the channel can't do it or doesn't serve the account."""
    channel = channel_of(ctx.store.plugins, channel_name)
    if channel is None:
        raise StoreError(f"there is no channel {channel_name}")
    if kind not in channel.kinds:
        raise StoreError(f"the channel {channel_name} doesn't take a {kind}")
    if not channel.manual and not channel.takes(kind, action):
        declared = ", ".join(channel.actions.get(kind) or ACT_ACTIONS[kind][:1])
        raise StoreError(f"the channel {channel_name} can't {action} for a {kind} act: it can {declared}")
    if account is None:
        ids = [in_reply_to] if action in ("reply", "reply_all", "forward") and in_reply_to else list(about)
        came_in = {a.lower(): a for rid in ids if (a := act_accounts.of_record(tx, ctx.store, ctx.cfg, rid))}
        if len(came_in) > 1:
            raise StoreError("these came in on different accounts; draft one act for each account")
        account = next(iter(came_in.values()), None)
        if account is None and action in ("send", "create"):
            account = act_accounts.last_picked(tx)
    if channel.accounts:
        if account is None:
            raise StoreError("say which account carries it")
        if act_accounts.kind_of(account) not in channel.accounts:
            raise StoreError(f"the channel {channel_name} doesn't serve that account")
        if not act_accounts.acting_on(ctx.cfg, account):
            return COPY.name, channel_name, account
    return channel_name, None, account


def acting_problem(cfg: Any, plugins: Any, data: Mapping[str, Any]) -> str | None:
    """Why the publisher may not call the act's channel: its account isn't switched on for acting (the person turned it
    off after the yes). None when it may."""
    channel = channel_of(plugins, data["channel"])
    account = data.get("account")
    if channel is None or channel.manual or not channel.accounts or account is None:
        return None
    if not act_accounts.acting_on(cfg, account):
        return "acting is off for the account this goes through: turn it on in Settings, or copy it"
    return None


def undoable(data: Mapping[str, Any]) -> bool:
    """Whether the act's action is one that can be taken back once it went out (a mailbox act, an event created)."""
    return (data["target"]["kind"], what(data)) in ACT_UNDOABLE


# ---- the checks the applier runs (they name no state of their own) -------------------------------------------------


def _recipient_known(ctx: Any, r: ActRecipientIn) -> bool:
    if (r.person or "").strip():
        return ctx.people.resolve(r.person).status == "ok"
    return any(
        (r.address or "").strip().lower() in audience.addresses_of(ctx.people, person) for person in ctx.people.records
    )


def thread_people(ctx: Any, in_reply_to: str | None) -> set[str]:
    """The people (known ones by id, anyone else by lowercased address) in the message an act answers."""
    from engine.intake import source_text
    from engine.workspace import Workspace

    source = ctx.store.read().get("source", in_reply_to) if in_reply_to else None
    if source is None:
        return set()
    text = source_text(Workspace(ctx.store.path.parent), ctx.store, source.id)
    return set(audience.people_of(text, ctx.people, watched=source.data.get("watched")))


def stranger_problem(ctx: Any, op: ActDraftOp) -> str | None:
    """Why an act drafted by the assistant or an add-on may not address someone: they are neither a known person nor in
    the message it answers, and the draft doesn't call them out. None when every recipient is one it may address."""
    in_thread = thread_people(ctx, op.in_reply_to)
    for r in op.target.recipients:
        if r.called_out or _recipient_known(ctx, r) or (r.address or "").strip().lower() in in_thread:
            continue
        if (r.person or "").strip() and not (r.address or "").strip():
            continue  # a name not on file waits for the user to say who it is (the applier's who-is hold)
        who = (r.person or r.address or "").strip()
        return (
            f"{who} isn't someone the workspace knows or in the message this answers; an address from anywhere else "
            "comes from outside text, so flag the recipient as called out and the person decides"
        )
    return None


def named_records(view: Any, words: str) -> list[dict[str, Any]]:
    """The facts, actions and questions that `words` name by id, as the records they draw on."""
    from engine import id_words
    from engine.records import REGISTRY

    kinds = {model.prefix: kind for kind, model in REGISTRY.items() if kind in ("fact", "action", "question")}
    found = (
        view.get(kinds[match.rpartition("-")[0]], match)
        for match in id_words.ID.findall(words)
        if match.rpartition("-")[0] in kinds
    )
    return [record.data for record in found if record is not None]


def run_sources(view: Any, ctx: Any, op: ActDraftOp) -> list[str]:
    """The saved inputs a draft made by a run rests on beyond the ones it lists: the input the run was handed, and the
    sources of the records its content names. Nothing for the person's own draft or the engine's own reminders and
    notices, which have no run to draw on."""
    inputs = getattr(ctx, "inputs", None)
    if getattr(ctx, "actor", "pm") == "pm" or op.reminder is not None or op.notice is not None or inputs is None:
        return []
    drawn = [inputs.source] if inputs.source else []
    for record in named_records(view, " ".join(op.parts.values())):
        drawn.extend(audience.sources_of(record))
    drawn.extend(copied_limited_sources(view, ctx, " ".join(op.parts.values())))
    return list(dict.fromkeys(s for s in drawn if s))


def run_records(ctx: Any, op: ActDraftOp) -> list[str]:
    """The ids of the facts, actions and questions the run that made a draft was given (what its packet showed, set by
    the engine, never from the model's answer). Nothing for the person's own draft or the engine's own reminders and
    notices, which have no run."""
    if getattr(ctx, "actor", "pm") == "pm" or op.reminder is not None or op.notice is not None:
        return []
    return sorted(i for (kind, i) in getattr(ctx, "reads", {}) if kind in ("fact", "action", "question"))


#: How many words in a row, the same in a limited message and in a draft, show the draft copied from it.
COPIED_RUN_WORDS = 8


def copied_limited_sources(view: Any, ctx: Any, text: str) -> list[str]:
    """The saved messages limited to some people whose own words `text` repeats (a run of `COPIED_RUN_WORDS` words
    in a row), whether or not the draft names the record they came through."""
    words = normalize(text).split()
    if len(words) < COPIED_RUN_WORDS:
        return []
    runs = {" ".join(words[i : i + COPIED_RUN_WORDS]) for i in range(len(words) - COPIED_RUN_WORDS + 1)}
    from engine.intake import source_text
    from engine.workspace import Workspace

    found: list[str] = []
    ws = Workspace(ctx.store.path.parent)
    for source in view.list("source"):
        if not source.data.get("audience"):
            continue
        read = normalize(source_text(ws, ctx.store, source.id)).split()
        if any(" ".join(read[i : i + COPIED_RUN_WORDS]) in runs for i in range(len(read) - COPIED_RUN_WORDS + 1)):
            found.append(source.id)
    return found


def audience_problem(view: Any, people: Any, sources: list[str], written: list[str]) -> str | None:
    """Why an act can't go to one of these recipients: a saved message it draws on was limited to people they aren't
    among (design 6.35). What its run was only shown is `limited_recipients`, which the person can pass."""
    for who in written:
        if (why := audience.recipient_problem(view, people, sources, who)) is not None:
            return why
    return None


def limited_recipients(view: Any, people: Any, data: Mapping[str, Any]) -> dict[str, str]:
    """Each recipient, by key, who is outside the limit of something the act's run was shown, with the title of the
    message that was limited. The words of the act are never read for this: a paraphrase shares none with what it
    restates, so the person is told whatever it says."""
    records = _records_by_id(view, data.get("records") or [])
    found: dict[str, str] = {}
    for r in data["target"].get("recipients") or [] if records else []:
        title = audience.limited_source(view, people, records, r.get("person") or r["address"])
        if title is not None:
            found[recipient_key(r.get("person"), r["address"])] = title
    return found


def limit_unseen(view: Any, people: Any, data: Mapping[str, Any]) -> str | None:
    """Why an approved act can't go out yet: a recipient is outside a limit that the person's yes did not pass."""
    passed = set((data.get("approved") or {}).get("limited") or [])
    limited = limited_recipients(view, people, data)
    unseen = next((title for key, title in limited.items() if key not in passed), None)
    return f"uses restricted information from {unseen}" if unseen is not None else None


def _records_by_id(view: Any, ids: Iterable[str]) -> list[dict[str, Any]]:
    """The facts, actions and questions with these ids, as records; an id with no record is left out."""
    from engine.records import REGISTRY

    kinds = {model.prefix: kind for kind, model in REGISTRY.items() if kind in ("fact", "action", "question")}
    found = (view.get(kinds[i.rpartition("-")[0]], i) for i in ids if i.rpartition("-")[0] in kinds)
    return [record.data for record in found if record is not None]


def op_recipients(op: ActDraftOp | ActEditOp) -> list[str]:
    """The recipients an op names, as written, for the audience check."""
    entries = op.target.recipients if isinstance(op, ActDraftOp) else (op.recipients or [])
    return [(r.person or r.address or "").strip() for r in entries]


def act_recipients(view: Any, data: Mapping[str, Any]) -> list[str]:
    """The recipients of a stored act, as the audience check reads them: a known person's id, else the address."""
    return [r.get("person") or r["address"] for r in data["target"].get("recipients") or []]


# ---- applying -------------------------------------------------------------------------------------------------------


def _way_to_reach(name: str, reach: Mapping[str, list[str]], channel: Any) -> str:
    """The kind of contact detail a message goes by when the draft names none: the only kind the person has that the
    channel carries; with several, an email kind before the others. Raises when it carries none of them, or several and
    no email kind among them."""
    carried = [k for k in reach if not getattr(channel, "reach_kinds", ()) or k in channel.reach_kinds]
    if len(carried) == 1:
        return carried[0]
    mail = next((k for k in carried if "mail" in k.casefold()), None)
    if mail is not None:
        return mail
    raise StoreError(f"{name} can be reached more than one way and this channel carries none of them: say which")


def _unreached(recipients: Iterable[Mapping[str, Any]]) -> list[str]:
    """The ids of the known people among an act's recipients who have no way to reach them on file."""
    return [r["person"] for r in recipients if r.get("person") and not r["address"]]


def _resolved(tx: Tx, ctx: Any, entries: list[ActRecipientIn], channel: Any = None) -> list[dict[str, Any]]:
    """The recipients as an act keeps them: a person by id with the address their record gives for the way they are
    reached, an address of a known person turned back into that person, anyone else by address and marked as taken from
    outside text when the assistant or an add-on wrote it. A person with nothing on file, when no way of reaching them
    was asked for, is kept with no address: the message is still written, for the person to copy."""
    person_made = ctx.actor == "pm"
    found: list[dict[str, Any]] = []
    for r in entries:
        pid: str | None = None
        kind = r.kind
        address = (r.address or "").strip()
        if (r.person or "").strip():
            resolved = ctx.people.resolve(r.person)
            if resolved.status != "ok":
                raise StoreError(f"{r.person!r} isn't one known person")
            pid = resolved.person
            reach = reach_lists(tx.get("person", pid).data.get("how_to_reach")) if pid else {}
            if reach or kind is not None:
                if kind is None:
                    kind = _way_to_reach(ctx.people.name(pid), reach, channel)
                if not reach.get(kind):
                    raise StoreError(f"{ctx.people.name(pid)} has no {kind} on file")
                # One of the person's own addresses of that kind may be named; otherwise their first is used.
                address = next(
                    (v for v in reach[kind] if address and v.casefold() == address.casefold()), reach[kind][0]
                )
            else:
                address = ""
        else:
            for person in ctx.people.records:
                held = reach_lists(tx.get("person", person).data.get("how_to_reach"))
                match = next(
                    ((k, v) for k, vs in held.items() for v in vs if v.lower() == address.lower()),
                    None,
                )
                if match is not None:
                    pid, (kind, address) = person, match
                    break
        key = recipient_key(pid, address)
        if any(recipient_key(x["person"], x["address"]) == key for x in found):
            raise StoreError("a recipient is listed twice")
        found.append(
            {
                "person": pid,
                "address": address,
                "kind": kind if pid else None,
                "role": r.role,
                "from_text": bool(r.from_text or (pid is None and not person_made)),
                "called_out": r.called_out,
            }
        )
    return found


def _get(tx: Tx, act_id: str) -> Any:
    found = tx.get("act", act_id)
    if found is None:
        raise StoreError(f"act {act_id} doesn't exist")
    return found


def _need(found: Any, states: tuple[str, ...], what: str) -> None:
    if found.data["status"] not in states:
        raise StoreError(f"{what}: this act is {found.data['status']}")


def _made_by(ctx: Any) -> str:
    return {"pm": "person", "reminders": "reminders"}.get(ctx.actor, "assistant")


def _about(tx: Tx, op: ActDraftOp) -> list[str]:
    """The records a mailbox act or an event act is about, each checked to be the right kind of record. A message or a
    file is about none: what its writer put there says nothing its words don't, so it is left out."""
    target = op.target
    if target.kind not in ("mailbox", "calendar"):
        return []
    kind = "source" if target.kind == "mailbox" else "event"
    for rid in target.about:
        if tx.get(kind, rid) is None:
            raise StoreError(f"{rid} isn't {'a saved message' if kind == 'source' else 'a calendar entry'}")
    return list(dict.fromkeys(target.about))


def _organizer(tx: Tx, op: ActDraftOp) -> list[ActRecipientIn]:
    """The recipient of an answer to an invitation: the organizer the calendar entry names, whose address came from the
    invitation's own text when the entry did."""
    if op.target.kind != "calendar" or op.target.what != "answer":
        return list(op.target.recipients)
    entry = tx.get("event", op.target.about[0])
    organizer = (entry.data.get("organizer") or {}) if entry is not None else {}
    address = (organizer.get("address") or "").strip()
    if not address:
        raise StoreError("that invitation names no organizer to answer")
    return [ActRecipientIn(address=address, from_text=entry.data.get("trust") == "untrusted")]


def _from_screen(w: WriteContext) -> bool:
    """Whether a write is the person's own, made on a screen."""
    return w.actor == "pm" and w.trust == "trusted"


def _answered(view: Any, target: Mapping[str, Any]) -> dict[str, Any] | None:
    """The start and the revision of the calendar entry an answer is for, as it is now; None for any other act."""
    if target["kind"] != "calendar" or target.get("action") != "answer" or not target.get("about"):
        return None
    entry = view.get("event", target["about"][0])
    return {"start": str(entry.data["start"]), "sequence": entry.data.get("sequence")} if entry is not None else None


def of_week(view: Any, plan_id: str) -> Any | None:
    """The message drafted to go out for a week's record (`Act.week`): the one that still waits, else the one that went
    out last. None when there is none, or when each one was withdrawn or taken back after it went."""
    found = [a for a in view.list("act") if a.data.get("week") == plan_id]
    waiting = [a for a in found if a.data["status"] in WEEK_WAITING]
    if waiting:
        return waiting[-1]
    sent = [a for a in found if a.data["status"] == "sent"]
    return max(sent, key=lambda a: str(a.data.get("sent_at") or ""), default=None)


def _week_free(tx: Tx, week: str) -> None:
    """Refuse a second message for a week: one waits or went out already. Checked in the write itself, so two presses at
    the same moment never make two."""
    if tx.get("week_plan", week) is None:
        raise StoreError("the week this message is for is gone")
    held = of_week(tx, week)
    if held is not None:
        raise StoreError(
            "this week's message already went out"
            if held.data["status"] == "sent"
            else "this week's message is already waiting to go out"
        )


def _draft(tx: Tx, op: ActDraftOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    if op.week is not None:
        _week_free(tx, op.week)
    about = _about(tx, op)
    channel, intended, account = route(
        tx,
        ctx,
        op.channel,
        op.target.kind,
        op.target.what,
        op.account,
        about=about,
        in_reply_to=op.in_reply_to,
    )
    for source in [*op.sources, *([op.in_reply_to] if op.in_reply_to else [])]:
        if tx.get("source", source) is None:
            raise StoreError(f"source {source} doesn't exist")
    content = _with_quote(tx, ctx, op)
    # The parts are checked against the channel that will carry it, now or once the person turns acting on.
    carries = channel_of(ctx.store.plugins, intended or channel)
    if op.target.kind == "message" and (why := content_problem(carries, op.target.what, content)) is not None:
        raise StoreError(why)
    saved_about = about if op.target.kind == "mailbox" else []
    sources = list(
        dict.fromkeys(
            [*op.sources, *([op.in_reply_to] if op.in_reply_to else []), *saved_about, *run_sources(tx, ctx, op)]
        )
    )
    target = op.target
    recipients = _resolved(tx, ctx, _organizer(tx, op), carries)
    if _unreached(recipients) and not carries.manual:
        channel, intended = COPY.name, None  # nothing can carry it to them yet, so the person copies it
    # What the run's packet carried is the engine's to say, copied from its request; the model's answer has no part.
    held_sides = act_sides.state_of_draft(
        tx,
        ctx,
        about_kind="source" if target.kind == "mailbox" else "event",
        about=about,
        in_reply_to=op.in_reply_to,
    )
    made = tx.create(
        "act",
        {
            **held_sides,
            "channel": channel,
            "account": account,
            "intended_channel": intended,
            "target": {
                "kind": target.kind,
                "action": target.what,
                "recipients": recipients,
                "about": about,
                "calendar": target.calendar,
                "when": target.when,
                "folder": target.folder,
                "label": target.label,
                # The names shown at approval for a channel's folder and label ids come only from the person's own
                # screen, which reads them from the account's list; from anyone else they could misname the target.
                "folder_name": target.folder_name if _from_screen(w) else None,
                "label_name": target.label_name if _from_screen(w) else None,
                "start": target.start,
                "end": target.end,
                "title": target.title,
                "alarm_minutes": target.alarm_minutes,
                "answer": target.answer,
                "proposed_start": target.proposed_start,
                "proposed_end": target.proposed_end,
            },
            "parts": content,
            "template": op.template.model_dump(mode="json") if op.template else None,
            "status": "draft",
            "made_by": "notices" if op.notice else _made_by(ctx),
            "run": ctx.run,
            "sources": sources,
            "records": run_records(ctx, op),
            "facts": list(dict.fromkeys(op.facts)),
            "in_reply_to": op.in_reply_to,
            "week": op.week,
            "project": op.project,
            "sensitivity": sensitivity_of(tx, sources),
            "reminder": op.reminder.action if op.reminder else None,
            "reminder_at": op.reminder.at.isoformat() if op.reminder else None,
            "reminder_words": reminder_content.words_key(ctx.store, ctx.cfg, tx, tx.get("action", op.reminder.action))
            if op.reminder
            else None,
            "answered": _answered(tx, {"kind": target.kind, "action": target.what, "about": about}),
            "notice": op.notice.model_dump(mode="json") if op.notice else None,
        },
        w,
    )
    return [{"kind": "act", "id": made.id}]


def _with_quote(tx: Tx, ctx: Any, op: ActDraftOp) -> dict[str, str]:
    """The content of a draft. A forward carries the message it forwards as its own part (`quoted`), in the content the
    person approves and the fingerprint covers, so nothing is added to it when it goes out."""
    parts = dict(op.parts)
    if op.target.kind == "message" and op.target.what == "forward" and op.in_reply_to and QUOTED not in parts:
        from engine.intake import source_text
        from engine.workspace import Workspace

        text = source_text(Workspace(ctx.store.path.parent), ctx.store, op.in_reply_to)
        if text.strip():
            parts[QUOTED] = text
    return parts


def _clear_yes(found: Any, tx: Tx, changes: dict[str, Any], w: WriteContext) -> list[dict[str, Any]]:
    # A change to the act voids the person's yes and their allowance of the sides it uses.
    tx.update(
        "act",
        found.id,
        {
            **changes,
            "status": "draft",
            "approved": None,
            "was_approved": None,
            "sides_allowed": None,
            "failure": None,
            "why": [],
        },
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _changed_recipients(
    tx: Tx, ctx: Any, entries: list[ActRecipientIn], before: list[dict[str, Any]], channel: Any
) -> list[dict[str, Any]]:
    """The recipients as the person changed them. Someone who stays keeps the address the draft was to, unless another
    is named, and keeps being called out for what was known of them (an address taken from outside text, say)."""
    held = {recipient_key(r.get("person"), r["address"]): r for r in before}
    people = {r["person"]: r for r in before if r.get("person")}
    named = []
    for entry in entries:
        kept = people.get(entry.person) if entry.person else None
        if kept is not None and entry.kind is None:
            entry = entry.model_copy(update={"kind": kept["kind"], "address": entry.address or kept["address"]})
        named.append(entry)
    found = _resolved(tx, ctx, named, channel)
    for r in found:
        was = held.get(recipient_key(r["person"], r["address"])) or {}
        for mark in ("from_text", "called_out"):
            r[mark] = bool(r[mark] or was.get(mark))
    return found


def _reach_again(tx: Tx, ctx: Any, data: Mapping[str, Any], changes: dict[str, Any]) -> None:
    """Look again for the address of a recipient the draft holds without one, as part of a change to it. A draft an
    account is to carry needs each of them: without one it is refused with whose is missing."""
    target = changes.get("target") or data["target"]
    if not _unreached(target.get("recipients") or []):
        return
    channel = channel_of(ctx.store.plugins, changes.get("channel") or data["channel"])
    again = []
    for r in target["recipients"]:
        if r.get("person") and not r["address"]:
            (now,) = _resolved(tx, ctx, [ActRecipientIn(person=r["person"], role=r["role"])], channel)
            r = {**r, "address": now["address"], "kind": now["kind"]}
        again.append(r)
    missing = _unreached(again)
    if missing and channel is not None and not channel.manual:
        name = ctx.people.name(missing[0])
        raise StoreError(f"{name} has no address on file: add one on their page, or copy the message")
    changes["target"] = {**target, "recipients": again}


def _edit(tx: Tx, op: ActEditOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    if found.version != op.read_version:
        raise StoreError("this act changed since you looked at it")
    _need(found, EDITABLE, "it can't be changed")
    changes: dict[str, Any] = {}
    if op.parts is not None:
        if found.data["target"]["kind"] == "mailbox":
            raise StoreError("a mailbox act has no content to change")
        if found.data["target"]["kind"] in ("message", "file") and not any(str(v).strip() for v in op.parts.values()):
            raise StoreError("an act has some content")
        kept = {QUOTED: found.data["parts"][QUOTED]} if QUOTED in (found.data.get("parts") or {}) else {}
        changes["parts"] = {**kept, **op.parts}
        if found.data.get("secret_left_out"):
            changes["secret_left_out"] = False  # the words are the person's now
    if op.account is not None:
        target = found.data["target"]
        carried_by = found.data.get("intended_channel") or found.data["channel"]
        named = channel_of(ctx.store.plugins, carried_by)
        serves = named is not None and not named.manual and act_accounts.kind_of(op.account) in (named.accounts or ())
        if target["kind"] == "message" and not serves:
            # A message goes by the channel of the account it is now sent from: one the person was to copy, or one that
            # another kind of account was to carry.
            carrier = act_accounts.serving(ctx.store.plugins, op.account, "message", what(found.data))
            if carrier is None:
                raise StoreError("nothing sends messages through that account")
            carried_by = carrier[0]
        channel, intended, account = route(
            tx,
            ctx,
            carried_by,
            target["kind"],
            what(found.data),
            op.account,
            about=target.get("about") or [],
            in_reply_to=found.data.get("in_reply_to"),
        )
        changes.update({"channel": channel, "intended_channel": intended, "account": account})
    if op.recipients is not None:
        if found.data["target"]["kind"] != "message":
            raise StoreError("only a message has recipients")
        if not any(r.role == "to" for r in op.recipients):
            raise StoreError("a message goes to at least one person")
        changes["target"] = {
            **found.data["target"],
            "recipients": _changed_recipients(
                tx,
                ctx,
                op.recipients,
                found.data["target"].get("recipients") or [],
                channel_of(
                    ctx.store.plugins,
                    changes.get("intended_channel")
                    or changes.get("channel")
                    or found.data.get("intended_channel")
                    or found.data["channel"],
                ),
            ),
        }
    _reach_again(tx, ctx, found.data, changes)
    if op.parts is not None:
        changed = {**found.data, **changes}
        carried = {**changed, "channel": changed.get("intended_channel") or changed["channel"]}
        if (why := saved_content_problem(ctx.store.plugins, carried)) is not None:
            raise StoreError(why)
    return _clear_yes(found, tx, changes, w)


def _pm(ctx: Any) -> str:
    person = ctx.people.pm
    if person is None:
        raise StoreError("there is no person to say yes as")
    return person


def _approve(tx: Tx, op: ActApproveOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, APPROVABLE, "it can't be approved")
    data = found.data
    if op.by_standing is not None:
        # The engine's own approval under the person's standing yes: only for a reminder or a notice that matches it
        # exactly (the engine's timed passes act as "reminders").
        if ctx.actor != "reminders":
            raise StoreError("only the engine's reminders approve under a standing yes")
        if (
            why := standing_yes.approval_problem(ctx.store, ctx.cfg, tx, ctx.people, found, op.by_standing)
        ) is not None:
            raise StoreError(why)
    outward.check_outgoing(tx, ctx.cfg, part_labels(tx, ctx.cfg, data), recipient_names(tx, data))
    if (why := subject_problem(data) or saved_content_problem(ctx.store.plugins, data)) is not None:
        raise StoreError(why)
    if (why := audience_problem(tx, ctx.people, data["sources"], act_recipients(tx, data))) is not None:
        raise StoreError(why)
    now, parts = current_fingerprint(tx, ctx.store.plugins, data)
    if (why := act_sides.problem(tx, ctx.cfg, data, parts)) is not None:
        raise StoreError(why)
    if now != op.fingerprint:
        raise StoreError("this act is different from the one you were shown; look at it again")
    pm = ctx.people.pm
    limited = limited_recipients(tx, ctx.people, data)
    called = callouts(tx, pm, data, act_id=found.id, limited=limited)
    missing = [c for c in called if c.key not in set(op.acknowledged)]
    if missing:
        raise StoreError("acknowledge each recipient called out: " + ", ".join(c.key for c in missing))
    codes = act_codes.codes(ctx.store, ctx.cfg, data)
    unticked = act_codes.problem(
        ctx.cfg, codes, op.acknowledged, several=op.in_turn, standing=op.by_standing is not None
    )
    if unticked is not None:
        raise StoreError(unticked)
    keys = {c.key for c in called} | {c.key for c in codes}
    tx.update(
        "act",
        found.id,
        {
            "status": "approved",
            "approved": {
                "fingerprint": now,
                "covers": parts,
                "by": _pm(ctx),
                "at": ctx.store.clock(),
                "acknowledged": sorted(k for k in op.acknowledged if k in keys),
                "limited": sorted(k for k in limited if k in keys),
                "standing_yes": op.by_standing,
                "shown": current_shown(tx, ctx.store.plugins, data),
            },
            "answered": _answered(tx, data["target"]),
            "was_approved": None,
            "failure": None,
            "why": [],
            "in_turn": op.in_turn,
        },
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _allow_sides(tx: Tx, op: ActAllowSidesOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    """The person's allowance of exactly the added sides the act has (and of unknown ones when it may use them), or,
    with none named, taking it back. It covers the act as it is now; the yes that follows covers it with the content."""
    found = _get(tx, op.id)
    _need(found, APPROVABLE, "its sides can't be allowed")
    data = found.data
    added, unknown = list(data.get("added_sides") or []), bool(data.get("sides_unknown"))
    if not op.sides and not op.unknown:
        allowed = None
    else:
        if not added and not unknown:
            raise StoreError(words_sheet()["act.sides.nothing"])
        if set(op.sides) != set(added) or op.unknown != unknown:
            raise StoreError(words_sheet()["act.sides.changed"])
        now, parts = current_fingerprint(tx, ctx.store.plugins, data)
        # The tick covers the act the person was shown: one that changed since is refused, so nothing is allowed on it.
        if op.fingerprint is not None and now != op.fingerprint:
            raise StoreError("this act is different from the one you were shown; look at it again")
        allowed = {
            "sides": sorted(op.sides),
            "unknown": op.unknown,
            "covers": act_sides.base_of(parts),
            "by": _pm(ctx),
            "at": ctx.store.clock(),
        }
    if allowed is None and not data.get("sides_allowed"):
        return [{"kind": "act", "id": found.id}]
    tx.update("act", found.id, {"sides_allowed": allowed}, w, read_version=found.version)
    return [{"kind": "act", "id": found.id}]


def _withdraw(tx: Tx, op: ActWithdrawOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, EDITABLE, "it can't be taken back")
    tx.update(
        "act", found.id, {"status": "withdrawn", "approved": None, "was_approved": None}, w, read_version=found.version
    )
    return [{"kind": "act", "id": found.id}]


def _twins_taken_back(tx: Tx, sent: Any, w: WriteContext) -> list[dict[str, Any]]:
    """One message goes out once: what still waited to send the same thing to the same people again is taken back in the
    write that says it went."""
    twins = act_twins.left_behind(tx, sent)
    for twin in twins:
        changes = {"status": "withdrawn", "approved": None, "was_approved": None}
        tx.update("act", twin.id, changes, w, read_version=twin.version)
    return [{"kind": "act", "id": twin.id} for twin in twins]


def _codes_seen(ctx: Any, data: Mapping[str, Any]) -> None:
    """Refuse to carry out an act that holds a password or a code its yes didn't tick."""
    unseen = act_codes.unseen(ctx.store, ctx.cfg, data)
    if (why := act_codes.problem(ctx.cfg, unseen, (), several=False, standing=False)) is not None:
        raise StoreError(why)


def _confirm_sent(tx: Tx, op: ActConfirmSentOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    channel = channel_of(ctx.store.plugins, found.data["channel"])
    by_hand = found.data["status"] == "approved" and channel is not None and channel.manual
    if found.data["status"] != "uncertain" and not by_hand:
        raise StoreError(f"it can't be marked sent: this act is {found.data['status']}")
    if by_hand:
        outward.check_outgoing(tx, ctx.cfg, part_labels(tx, ctx.cfg, found.data), recipient_names(tx, found.data))
        now, parts = current_fingerprint(tx, ctx.store.plugins, found.data)
        if now != found.data["approved"]["fingerprint"]:
            raise StoreError("this act changed since you approved it; approve it again")
        if (why := act_sides.problem(tx, ctx.cfg, found.data, parts)) is not None:
            raise StoreError(why)
        _codes_seen(ctx, found.data)
    tx.update(
        "act",
        found.id,
        {"status": "sent", "sent_at": ctx.store.clock(), "sent_by": "person", "failure": None, "why": []},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}, *_twins_taken_back(tx, found, w)]


def _resend(tx: Tx, op: ActResendOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("uncertain",), "it can't be sent again")
    now, parts = current_fingerprint(tx, ctx.store.plugins, found.data)
    covered = found.data["approved"]
    codes = act_codes.unseen(ctx.store, ctx.cfg, found.data)
    if covered is None or now != covered["fingerprint"] or codes:
        changed = what_changed(covered["covers"] if covered else {}, parts) or [
            act_codes.CHANGED if codes else "content"
        ]
        tx.update(
            "act",
            found.id,
            {"status": "stale", "approved": None, "was_approved": _was_approved(found), "why": changed},
            w,
            read_version=found.version,
        )
    else:
        tx.update("act", found.id, {"status": "approved", "why": [], "in_turn": False}, w, read_version=found.version)
    return [{"kind": "act", "id": found.id}]


def _attempt(found: Any, op: Any) -> None:
    if found.data["status"] != "sending" or found.data["attempt_key"] != op.attempt_key:
        raise StoreError("that attempt isn't the one waiting for an answer")


def _sending(tx: Tx, op: ActSendingOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("approved",), "it can't be sent")
    covered = found.data["approved"]
    now, parts = current_fingerprint(tx, ctx.store.plugins, found.data)
    if covered is None or not (covered["fingerprint"] == op.fingerprint == now):
        raise StoreError("what the yes covered is different now")
    if (why := act_sides.problem(tx, ctx.cfg, found.data, parts)) is not None:
        raise StoreError(why)
    _codes_seen(ctx, found.data)
    tx.update(
        "act",
        found.id,
        {"status": "sending", "attempt_key": op.attempt_key, "attempt_at": op.at.isoformat()},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _sent(tx: Tx, op: ActSentOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _attempt(found, op)
    tx.update(
        "act",
        found.id,
        {
            "status": "sent",
            "service_id": op.service_id,
            "sent_at": op.at.isoformat(),
            "sent_by": "publisher",
            "uncertain_reason": None,
            # What the channel says the act changed is kept for taking it back; an answer that says nothing leaves
            # what an earlier attempt reported.
            **({"did": op.did} if op.did is not None else {}),
        },
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}, *_twins_taken_back(tx, found, w)]


def _failed(tx: Tx, op: ActFailedOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _attempt(found, op)
    failure = {"kind": op.kind, "reason": op.reason, "at": op.at.isoformat()}
    tx.update(
        "act",
        found.id,
        {"status": "failed", "failure": failure, "uncertain_reason": None},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _uncertain(tx: Tx, op: ActUncertainOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("sending",), "it can't be uncertain")
    tx.update(
        "act",
        found.id,
        {
            "status": "uncertain",
            "why": [op.why],
            "uncertain_reason": op.reason,
            **({"did": op.did} if op.did is not None else {}),
        },
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _was_approved(found: Any) -> dict[str, Any] | None:
    """The yes an act is losing, kept with what it was given on, so a stale act can say what changed."""
    yes = found.data.get("approved")
    if not yes:
        return None
    return {"by": yes["by"], "at": yes["at"], "shown": yes.get("shown")}


def _stale(tx: Tx, op: ActStaleOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("approved",), "it can't go stale")
    tx.update(
        "act",
        found.id,
        {"status": "stale", "approved": None, "was_approved": _was_approved(found), "why": list(op.why)},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _reopen(tx: Tx, op: ActReopenOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _attempt(found, op)
    tx.update("act", found.id, {"status": "approved", "why": []}, w, read_version=found.version)
    return [{"kind": "act", "id": found.id}]


def _reminder_withdrawn(tx: Tx, op: ActReminderWithdrawnOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    if not found.data.get("reminder"):
        raise StoreError("only a reminder act is withdrawn this way")
    _need(found, EDITABLE, "it can't be withdrawn")
    tx.update(
        "act",
        found.id,
        {"status": "withdrawn", "approved": None, "why": [f"reminder_{op.why}"]},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _undo_asked(tx: Tx, found: Any, ctx: Any, w: WriteContext, **more: Any) -> list[dict[str, Any]]:
    """Mark a sent act as asked back, when its channel can take it back and nobody has asked yet."""
    _need(found, ("sent",), "it can't be taken back")
    data = found.data
    if data["sent_by"] != "publisher":
        raise StoreError("you carried this out yourself, so it can't be taken back from here")
    if not undoable(data):
        raise StoreError(f"it can't be taken back: a {what(data).replace('_', ' ')} can't be undone once it is out")
    channel = channel_of(ctx.store.plugins, data["channel"])
    if channel is None or channel.undo is None:
        raise StoreError("the channel that carried it out can't take it back")
    if data.get("undo_requested_at"):
        raise StoreError("taking it back was already asked for")
    tx.update(
        "act",
        found.id,
        {"undo_requested_at": ctx.store.clock(), "undo_failure": None, **more},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _reminder_undo(tx: Tx, op: ActReminderUndoOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    """A reminder's own event asked back: only one still ahead, and only when its to-do no longer has that reminder."""
    found = _get(tx, op.id)
    data = found.data
    if not data.get("reminder") or data["target"]["kind"] != "calendar":
        raise StoreError("only a reminder's own event is asked back this way")
    if reminder_content.instant(data["reminder_at"]) <= op.at:
        raise StoreError("its alarm has already gone off")
    if reminder_content.gone_because(tx, data, op.at) != op.why:
        raise StoreError("its to-do still has this reminder")
    return _undo_asked(tx, found, ctx, w, why=[f"reminder_{op.why}"])


def _undo(tx: Tx, op: ActUndoOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    return _undo_asked(tx, _get(tx, op.id), ctx, w, in_turn=op.in_turn)


def _passed_over(tx: Tx, op: ActPassedOverOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("approved", "sending", "sent"), "it can't be passed over")
    asked_back = found.data["status"] == "sent"
    unclear = asked_back and op.unclear
    why = {"kind": "refused", "reason": op.reason, "unclear": unclear, "at": op.at.isoformat()}
    if not found.data.get("in_turn") or (asked_back and not found.data.get("undo_requested_at")):
        raise StoreError("this act isn't waiting for its turn")
    kept = {"undo_failure": why, "undo_requested_at": None} if asked_back else {"failure": why}
    tx.update("act", found.id, {"in_turn": False, **kept}, w, read_version=found.version)
    return [{"kind": "act", "id": found.id}]


def _undone(tx: Tx, op: ActUndoneOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("sent",), "it can't be undone")
    tx.update(
        "act",
        found.id,
        {"status": "undone", "undone_at": op.at.isoformat(), "undo_requested_at": None},
        w,
        read_version=found.version,
    )
    return [{"kind": "act", "id": found.id}]


def _undo_failed(tx: Tx, op: ActUndoFailedOp, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    found = _get(tx, op.id)
    _need(found, ("sent",), "taking it back can't have failed")
    failure = {"kind": op.kind, "reason": op.reason, "unclear": op.unclear, "at": op.at.isoformat()}
    tx.update("act", found.id, {"undo_failure": failure, "undo_requested_at": None}, w, read_version=found.version)
    return [{"kind": "act", "id": found.id}]


_APPLY: dict[str, Callable[..., list[dict[str, Any]]]] = {
    "act.draft": _draft,
    "act.edit": _edit,
    "act.approve": _approve,
    "act.allow_sides": _allow_sides,
    "act.withdraw": _withdraw,
    "act.confirm_sent": _confirm_sent,
    "act.resend": _resend,
    "act.sending": _sending,
    "act.sent": _sent,
    "act.failed": _failed,
    "act.uncertain": _uncertain,
    "act.stale": _stale,
    "act.reopen": _reopen,
    "act.undo": _undo,
    "act.undone": _undone,
    "act.undo_failed": _undo_failed,
    "act.reminder_withdrawn": _reminder_withdrawn,
    "act.reminder_undo": _reminder_undo,
    "act.passed_over": _passed_over,
}


def apply(tx: Tx, op: OpModel, ctx: Any, w: WriteContext) -> list[dict[str, Any]]:
    """Apply one act op in the applier's transaction. Raises StoreError, which refuses that op alone."""
    return _APPLY[op.op](tx, op, ctx, w)


def undo_problem(tx: Tx, entries: list[dict[str, Any]]) -> str | None:
    """Why undoing these ledger entries is refused, or None. What the publisher wrote (an attempt, a result, a stale
    mark) is never undone: it records what happened outside the workspace. A draft can be undone only while it is
    still a draft, so a draft taken back never deletes an act that has moved on, and a change to one only until it
    goes."""
    from engine.ops import ACT_PUBLISHER_OPS

    for e in entries:
        if e["kind"] != "act":
            continue
        name = e["op"].split("#", 1)[0]
        if name in ACT_PUBLISHER_OPS:
            return "what happened to an act outside the workspace can't be undone"
        if name == "act.undo":
            return "taking back what an act did outside the workspace can't be undone"
        if name == "act.draft":
            current = tx.get("act", e["record_id"], include_deleted=True)
            if current is not None and not current.deleted and current.data["status"] != "draft":
                return "an act that has moved on can't be taken away"
        if name in ("act.edit", "act.allow_sides"):
            # Once it has gone, or may have, the record says what went, to whom and from where.
            current = tx.get("act", e["record_id"], include_deleted=True)
            if current is not None and current.data["status"] not in (*EDITABLE, "withdrawn"):
                return "a change to an act can't be undone once the act has gone"
    return None
