"""Replies owed (design 6.32, 6.35): which messages ask the person something nobody has answered, the Today line for
each open one, and the endings the rules take on their own.

A reply owed is an action with `reply_owed`, `replies_to` (the message's source) and `asker` (the person it is to). The
rules in `engine.replies_owed` decide, from the message's own headers and new text, whether a reply is owed at all; the
applier asks them before it makes the action. A message the person sent to the asker on the same conversation after the
ask may answer it: the rules only note that on the sent message's request (`mark_candidates`), and the assistant,
reading the message with the ask beside it (`packet_section`), decides whether it answers, answers part or answers
nothing. Everything else here reads."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from engine import action_reads, reply_ended
from engine.automatic_mail import from_a_program
from engine.blocked import standing_hold
from engine.contacts import all_values
from engine.mail_addresses import NO_SENDER, listed, one, unread
from engine.mail_threads import ThreadCandidate, normalize_subject, thread_key
from engine.names import PacketPeople, People
from engine.origin import source_origin
from engine.own_accounts import mailbox_addresses, own_names
from engine.replies_owed import Address, Message, reply_owed, waiver_phrase
from engine.reply_split import handed_in, split_message
from engine.untrusted import neutralize

#: What the rules say that means no reply is owed, because it is mechanical. Anything else (a question for someone
#: else, a request phrased without a question, a waiting period, a message that says no reply is needed) is left to the
#: reading step, never refused here.
NO_REPLY = ("automatic", "sent_by_you")
#: What the change that ends a reply owed records as the rule that made it, so a list of what was done without the
#: person can say a rule did it.
ANSWERED_RULE = "reply_answered"
#: A header line: a name with no space in it, or "Sent as", the one line of two words a mail connector writes among them
#: (a mailing list, an automatic reply).
_HEADER = re.compile(r"^([A-Za-z][A-Za-z-]*|Sent as):[ \t]*(.*)$")
#: The fields a mail program shows above a message, which end a header that no empty line follows.
_FIELDS = frozenset(
    {"from", "to", "cc", "bcc", "subject", "date", "sent", "received", "reply-to", "importance", "labels", "sent as"}
)
#: Where a reply owed whose message is gone sorts: first, as the one waiting longest.
UNDATED = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Read:
    """A message as its saved text and details give it: who sent it, to whom (`to`, `cc`), when, what it is about, and
    its new text with the quoted history and signature taken off. Each person is an address already read, never text to
    be read again. `sender` has no address when the message gives only a name, and nothing at all when it names nobody;
    `senders` is everyone on a From line that names several. `reply_to` is where it asks for replies, and `automatic`
    the kind of automatic mail its headers say it is, or None."""

    sender: Address
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    subject: str
    received: datetime | None
    body: str
    new_text: str
    reply_to: tuple[Address, ...] = ()
    automatic: str | None = None
    senders: tuple[Address, ...] = ()
    #: The entries on its To and Cc lines, and where it asks for replies, that give no readable address, as written.
    unread: tuple[str, ...] = ()


#: The check on something new that rests on the message quoted below the person's own words in mail they sent.
QUOTED_BELOW = "quoted-in-own-mail"


def _split_head(lines: list[str]) -> tuple[dict[str, str], int] | None:
    """The header lines a list of lines starts with and how many lines they and the empty line after them take."""
    headers: dict[str, str] = {}
    current: str | None = None
    plain = 0  # the lines so far that are fields every message has, all of them from the first
    for at, line in enumerate(lines):
        if not line.strip():
            return headers, at + 1
        if line[0] in " \t":
            if current is not None:
                headers[current] += " " + line.strip()
                plain += plain == at
            continue
        found = _HEADER.match(line)
        if found is None:
            break
        current = found.group(1).lower()
        headers[current] = (headers.get(current, "") + " " + found.group(2).strip()).strip()
        plain += plain == at and current in _FIELDS
    # A message pasted by hand often has no empty line after its header: the header is then only the fields every
    # message has, From among them, and the first line that is none of them opens the message.
    if plain == len(lines):
        return headers, plain
    head = _split_head([*lines[:plain], ""]) if plain else None
    return (head[0], plain) if head is not None and head[0].get("from") else None


def leading_headers(text: str) -> tuple[dict[str, str], str] | None:
    """The mail header lines a text starts with (lowercased names, folded lines joined) and the body after them, whether
    or not an empty line parts the two; None when its first lines are not header lines."""
    lines = handed_in(text).lstrip("\n").splitlines()
    found = _split_head(lines)
    return (found[0], "\n".join(lines[found[1] :])) if found is not None else None


def header_lines(text: str) -> int:
    """How many lines of the message itself its header takes, with the empty line after it; 0 with no header."""
    found = _split_head(handed_in(text).lstrip("\n").splitlines())
    return found[1] if found is not None else 0


def read_message(text: str, received: datetime | None = None, watched: Mapping[str, Any] | None = None) -> Read | None:
    """The message a text is, when it starts with mail header lines (From at least: a blind copy has no To line); None
    for anything else. `received` is when it came, used when the headers give no readable date. `watched` is what its
    source keeps of it (`Watched`): where it asks for replies and the kind of automatic mail it is, as its connector
    read them. A message saved without them is read from the lines of its text."""
    head = leading_headers(text)
    if head is None:
        return None
    headers, body = head
    if not headers.get("from"):
        return None
    when = received
    if headers.get("date"):
        try:
            when = parsedate_to_datetime(headers["date"])
        except (TypeError, ValueError, IndexError):
            when = received
    if when is not None and when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    kept = watched or {}
    sender = one(headers["from"])
    if not sender.email and (sender.name or "").casefold() == NO_SENDER:
        sender = Address("")
    asked = tuple(a for a in map(one, kept.get("reply_to") or ()) if a.email)
    return Read(
        sender=sender,
        to=listed(headers.get("to", "")),
        cc=listed(headers.get("cc", "")),
        subject=" ".join(headers.get("subject", "").split()),
        received=when,
        body=body,
        new_text=split_message(body).new,
        reply_to=asked or listed(headers.get("reply-to", "")),
        automatic=kept.get("automatic") or _automatic_in(headers),
        senders=listed(headers["from"]) or ((sender,) if sender.email else ()),
        unread=(
            *unread(", ".join(kept.get("reply_to") or ()) or headers.get("reply-to", "")),
            *unread(headers.get("to", "")),
            *unread(headers.get("cc", "")),
        ),
    )


def read_source(ws: Any, source: Any, received: datetime | None = None) -> Read | None:
    """The message a saved source holds, with what its source kept of it; None when it isn't one that can be read."""
    return read_message(_read_source(ws, source), received, source.data.get("watched"))


def sent_by_me(view: Any, cfg: Any, sender: Address | str) -> bool:
    """Whether a From entry is one of the person's own addresses."""
    address = one(sender).email.casefold()
    return bool(address) and address in {a.email.casefold() for a in my_addresses(view, cfg)}


def my_addresses(view: Any, cfg: Any) -> list[Address]:
    """The addresses the person writes from: those their own record holds, those of the mailboxes they connected, and
    any of the names they sign in under that are addresses."""
    found: dict[str, Address] = {}
    person = view.get("person", cfg.workspace.user.person) if cfg.workspace.user.person else None
    values = all_values(person.data.get("how_to_reach")) if person is not None else []
    for value in [*values, *own_names(cfg), *mailbox_addresses(cfg)]:
        parsed = one(str(value))
        if parsed.email:
            found.setdefault(parsed.email.casefold(), parsed)
    return list(found.values())


def _automatic_in(headers: Mapping[str, str]) -> str | None:
    """The kind of automatic mail a message's own header lines say it is, or None. Decided by its marks alone: a subject
    that begins like an out-of-office notice is a hint for the assistant's reading (a colleague can write it), never a
    reason to refuse a reply. A list or bulk mark is a hint too."""
    kind = from_a_program(headers, headers.get("content-type") or "text/plain").kind
    return None if kind == "none" else kind


def _answers_itself(read: Read) -> bool:
    """Whether no person waits for a reply to this message. A message a program wrote for somebody, and which asks for
    replies at another address than its own (what a form on a website sends on), may be a person's question: that is
    the assistant's to read."""
    if read.automatic != "generated":
        return read.automatic is not None
    sender = read.sender.email.casefold()
    return not any(a.email.casefold() != sender for a in read.reply_to)


def _message(read: Read, subject: str) -> Message | None:
    if not read.sender.email or read.received is None:
        return None
    return Message(read.new_text, read.sender, read.to, read.cc, read.received, _answers_itself(read))


def refusal(
    view: Any, cfg: Any, text: str, received: datetime | None, watched: Mapping[str, Any] | None = None
) -> str | None:
    """Why no reply is owed for the message in `text`, in plain words, when the rules say so for certain: automatic
    mail or mail the person sent. None when a reply may be owed, and when the headers can't be read (the model's
    reading stands). `watched` is what its source keeps of it (`read_message`)."""
    read = read_message(text, received, watched)
    mine = my_addresses(view, cfg)
    if read is None or not mine:
        return None
    message = _message(read, read.subject)
    if message is None:
        return None
    found = reply_owed(message, mine, (), message.received, 0)
    return (
        f"no reply is owed to this message: {found.reason[:1].lower()}{found.reason[1:]}"
        if found.code in NO_REPLY
        else None
    )


def waiver(text: str) -> str | None:
    """The words of the message in `text` that say no reply is needed, when it reads as a message; None otherwise. The
    assistant is asked about them (the `reply-not-needed` lint); they refuse nothing."""
    read = read_message(text)
    return waiver_phrase(read.new_text) if read is not None else None


def asker_of(people: Any, text: str) -> str | None:
    """The one known person a message is from, by the address or name on its From line; None when it is nobody known."""
    read = read_message(text)
    if read is None:
        return None
    found = people.match_entries([read.sender])
    return next(iter(found)) if len(found) == 1 else None


# ---- the line on Today -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Owed:
    """An open reply owed: its `action`, the `text` of the action, who it is to (`asker`, a person id, or `sender`, the
    name as written when that is nobody known, with `sender_address`), the message's `subject` and when it came
    (`received`, in UTC), and the drafted `reply` with whether the person has `reviewed` it. A draft to nobody known, or
    for a message that can't be read, is not the reply yet: until the person has read it, it is `reply_unread`, since it
    may hold what the records say and anyone can write in and ask."""

    action: str
    text: str
    project: str | None
    asker: str | None
    sender: str | None
    subject: str
    received: datetime
    reply: str | None
    reviewed: bool
    #: What the assistant recorded about what the message asks (the action's own notes), none when it recorded nothing.
    asks: str | None = None
    #: The first lines of the message's new text, outside words, for when nothing was recorded and beside the reply box.
    message: str | None = None
    #: Where the message can be opened (design 7.5): its page in the mail service, else its saved text.
    origin: dict[str, Any] | None = None
    #: Whether the message came from outside the person's own words.
    outside: bool = False
    #: The address the message is from, when nobody known has it.
    sender_address: str | None = None
    #: The person whose name an unknown sender gives, at an address that isn't theirs.
    alike: str | None = None
    #: The assistant's draft to an unknown sender, until the person has read it.
    reply_unread: str | None = None
    #: Whether nothing says who asked: the message names nobody, or it can't be read.
    unsaid: bool = False
    #: Where a reply goes, when the message asks for replies at another address than the one it is from.
    reply_address: str | None = None
    #: The message it answers (a source id) and that message as read, for matching what the person sent.
    ask: str | None = None
    read: Read | None = None
    #: Whether a password, a code or an account number was left out of the drafted reply.
    secret_left_out: bool = False
    #: The facts the draft's answer comes from, each as (id, its words), for the person alone.
    facts: tuple[tuple[str, str], ...] = ()
    #: What the person has to add, when nothing known answers what was asked.
    needs: str | None = None


def _read_source(ws: Any, source: Any) -> str:
    path = ws.sources_dir / f"{source.data['content_hash']}.txt"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _stamp(value: Any) -> datetime:
    at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC)


#: How much of a message's new text a line carries.
MESSAGE_LINES = 6
MESSAGE_CHARS = 600


def message_excerpt(read: Read | None) -> str | None:
    """The first lines of a message's new text, cut at `MESSAGE_CHARS`; None for a message that can't be read."""
    if read is None:
        return None
    lines = [x.rstrip() for x in read.new_text.strip().splitlines()]
    kept = "\n".join(lines[:MESSAGE_LINES]).strip()
    if not kept:
        return None
    return kept if len(kept) <= MESSAGE_CHARS else kept[: MESSAGE_CHARS - 1].rstrip() + "\u2026"


def _asked_elsewhere(read: Read | None, people: Any) -> str | None:
    """The address a reply goes to when the message asks for replies at another than the one it is from, or None. The
    person's own addresses are left out, as a reply never goes to them."""
    if read is None:
        return None
    from_ = {a.email.casefold() for a in read.senders}
    asked = [a for a in read.reply_to if people is None or people.match_entries([a]) != {people.pm}]
    return ", ".join(a.email for a in asked) if any(a.email.casefold() not in from_ for a in asked) else None


def _facts(reader: Any, action: Mapping[str, Any]) -> list[Any]:
    """The facts a drafted reply rests on that are still there."""
    found = (reader.get("fact", fact) for fact in action.get("reply_from") or [])
    return [f for f in found if f is not None]


def plan(
    ws: Any,
    reader: Any,
    now: datetime | None = None,
    people: Any = None,
    only: str | None = None,
    ended: Iterable[Any] | None = None,
) -> list[Owed]:
    """The open replies owed, oldest message first: actions marked as a reply owed that are open and not on hold (a hold
    ends against `now`, the clock of the run that asks). `people` are the known people as they are now, so a sender
    added since is found, and one who only uses a known person's name is told apart. `only` is the one action to look
    at. `ended` are actions to read as they are in place of the open ones: those a reply sent from here ended."""
    from engine.note_titles import first_words

    found: list[Owed] = []
    wanted = action_reads.open_only(reader) if only is None else filter(None, [reader.get("action", only)])
    for action in wanted if ended is None else ended:
        d = action.data
        if not d.get("reply_owed"):
            continue
        if ended is None and (d.get("status") != "open" or standing_hold(reader, d, now=now)):
            continue
        source = reader.get("source", d["replies_to"]) if d.get("replies_to") else None
        read = read_source(ws, source, _stamp(source.data["received_at"])) if source is not None else None
        if read is not None:  # a message with no subject is named by its own first words, never by a header line
            subject = read.subject or first_words(read.new_text)
        else:
            subject = str(source.data["title"]) if source is not None else ""
        received = _stamp(source.data["received_at"]) if source is not None else UNDATED
        asker, sender, unknown, alike = d.get("asker"), None, None, None
        if read is not None and not asker:
            known = people.match_entries([read.sender]) if people is not None else set()
            asker = next(iter(known)) if len(known) == 1 else None
            if asker is None:
                unknown = read.sender.email or None
                sender = read.sender.name or unknown
                alike = people.same_name(read.sender) if people is not None else None
        # A stranger can ask for what the records hold: the draft to one, or for a message that can't be read, waits to
        # be read, never one press from sent.
        held = (asker is None or read is None) and not d.get("reply_reviewed")
        unread = d.get("reply") if held else None
        found.append(
            Owed(
                action.id,
                str(d["text"]),
                d.get("project"),
                asker,
                sender,
                normalize_subject(subject) or subject,
                received,
                None if unread else d.get("reply"),
                bool(d.get("reply_reviewed")),
                " ".join(str(d["notes"]).split()) if d.get("notes") else None,
                message_excerpt(read),
                source_origin(source),
                source is not None and source.data.get("trust") != "trusted",
                unknown,
                alike,
                unread,
                asker is None and sender is None,
                _asked_elsewhere(read, people),
                source.id if source is not None else None,
                read,
                bool(d.get("secret_left_out")) and not d.get("reply_reviewed"),
                tuple((f.id, str(f.data["text"])) for f in _facts(reader, d)),
                None if d.get("reply") else d.get("reply_needs"),
            )
        )
    return sorted(found, key=lambda x: (x.received, x.action))


# ---- the ending the rules take: the person's own sent mail -----------------------------------------------------------


def _bare(entries: Iterable[Address]) -> set[str]:
    return {a.email.casefold() for a in entries if a.email}


def _thread(ask: Read, ask_key: str, sent: Read, sent_key: str, days: int) -> bool:
    """Whether two messages are one conversation: by their headers when they carry them, else the same subject with a
    person in common within `days`. Both sides are the same call to `thread_key`, so one rule decides."""
    people_ask = sorted(_bare((ask.sender, *ask.reply_to, *ask.to, *ask.cc)))
    people_sent = sorted(_bare((sent.sender, *sent.to, *sent.cc)))
    if ask.received is None or sent.received is None or not people_ask or not people_sent:
        return False
    candidate = ThreadCandidate("ask", ask.subject, tuple(people_ask), ask.received, ask_key)
    try:
        key = thread_key(
            sent_key,
            None,
            None,
            sent.subject,
            people_sent,
            received=sent.received,
            candidates=[candidate],
            max_days=days,
        )
    except ValueError:
        return False
    return key == "ask"


def _quote_of(sent: Read) -> str:
    """The words of the sent message to cite: its first line of new text, or its subject line."""
    for line in sent.new_text.splitlines():
        if len(line.strip()) >= 3:
            return line.strip()[:200]
    return f"Subject: {sent.subject}"


@dataclass(frozen=True)
class Sent:
    """A message the person sent that the assistant hasn't read yet: its `request`, its thread `key`, and it as read."""

    request: Any
    key: str
    read: Read


def _key_of(source: Any) -> str:
    return str((source.data.get("watched") or {}).get("key") or source.id)


def _sent_unread(ws: Any, view: Any) -> list[Sent]:
    """The person's sent messages whose request is still queued, each opened once: a message the assistant has read is
    never opened again."""
    found = []
    for request in view.find("request", {"state": "queued", "task": "notes"}):
        source = view.get("source", request.data["source"]) if request.data.get("source") else None
        if source is None or not str(source.data.get("kind", "")).startswith("watched:"):
            continue
        if not (source.data.get("watched") or {}).get("by_you"):
            continue
        read = read_source(ws, source, _stamp(source.data.get("sent_at") or source.data["received_at"]))
        if read is not None and read.received is not None:
            found.append(Sent(request, _key_of(source), read))
    return found


def _asker_addresses(view: Any, owed: Owed, mine: set[str]) -> set[str]:
    """Every address a reply to this ask may have gone to: those the message itself gives (who it is from, and where it
    asks for replies), whoever that is, and those on the record of the person who asked."""
    person = view.get("person", owed.asker) if owed.asker else None
    kept = map(one, all_values(person.data.get("how_to_reach"))) if person is not None else ()
    written = (*owed.read.senders, *owed.read.reply_to) if owed.read is not None else ()
    return _bare((*written, *kept)) - mine


def asker_addresses(view: Any, owed: Owed) -> set[str]:
    """Every address a reply to this ask may go to (`_asker_addresses`)."""
    return _asker_addresses(view, owed, set())


def sent_candidates(view: Any, cfg: Any, owed: Owed, sent: list[Sent], mine: set[str]) -> list[Sent]:
    """The messages of `sent` that may answer this reply owed: each is on the same conversation, to the asker, and after
    the ask. Being one says nothing about whether it answers; that is the assistant's to read. `mine` are the person's
    own addresses."""
    asked = owed.read
    ask = view.get("source", owed.ask) if owed.ask else None
    if asked is None or asked.received is None or ask is None:
        return []
    addresses = _asker_addresses(view, owed, mine)
    return [
        s
        for s in sent
        if s.read.received > asked.received
        and addresses & _bare(s.read.to)
        and _thread(asked, _key_of(ask), s.read, s.key, cfg.steward.reply_thread_days)
    ]


def close_by_sent(
    ws: Any, store: Any, cfg: Any, action_id: str, source: Any, summary: str, now: datetime | None = None
) -> str:
    """End an open action as the person's own act because their sent message shows it done: `action.close`, credited
    to the person, with the sent message's words as the evidence, applied at once as a change made by the rule
    `ANSWERED_RULE`. Returns the changeset's id."""
    from engine.applier import Context, Inputs, apply_changeset
    from engine.ops import CHANGESET
    from engine.storage import WriteContext

    text = _read_source(ws, source)
    sent = read_message(text, _stamp(source.data["received_at"]))
    assert sent is not None
    op = {"op": "action.close", "id": action_id, "evidence": {"quote": _quote_of(sent)}}
    changeset = CHANGESET.validate_python({"summary": summary, "ops": [op]}, context={"op_models": store.plugins.ops})
    with store.transaction() as tx:
        request = tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "done",
                "source": source.id,
                "note": summary,
                "created_at": store.clock(),
            },
            WriteContext("engine", "trusted", "reply.ended"),
        )
    people = People(store, cfg)
    ctx = Context(
        store, cfg, people, ("action.close",), Inputs(request.id, source.id, text, "", "untrusted"), reporter=people.pm
    )
    cs_id = apply_changeset(changeset, [], ctx, run=None, now=now, extra={"by_rule": ANSWERED_RULE})
    with store.transaction() as tx:
        current = tx.get("request", request.id)
        tx.update(
            "request",
            request.id,
            {"changeset": cs_id},
            WriteContext("engine", "trusted", "reply.ended"),
            read_version=current.version,
        )
    return cs_id


def _by_sending(view: Any, request: Mapping[str, Any]) -> reply_ended.Ended:
    """What sending the message a request reads ended, when it was sent from here."""
    source = view.get("source", request["source"]) if request.get("source") else None
    return reply_ended.by_replies(view, reply_ended.act_of(view, source))


def _from_here(view: Any, request: Mapping[str, Any]) -> bool:
    """Whether the message a request reads was sent from here."""
    source = view.get("source", request["source"]) if request.get("source") else None
    return reply_ended.act_of(view, source) is not None


def mark_candidates(ws: Any, store: Any, cfg: Any) -> int:
    """Note on each of the person's sent messages, while the assistant has not yet read it, which replies owed it may
    answer (`may_answer` on its request): the open ones, and those that sending it from here ended already. One the
    person has undone, reopened or closed since is theirs, and never offered with that message. The rules close and
    open nothing: the assistant reads the message with the asks and decides. A request that already ran is left alone,
    so no work is run twice. Idempotent. Returns how many requests were changed."""
    from engine.storage import WriteContext

    view = store.read()
    sent = _sent_unread(ws, view)
    if not sent:
        return 0
    waiting = plan(ws, view)
    mine = {a.email.casefold() for a in my_addresses(view, cfg)}
    found: dict[str, list[str]] = {}
    theirs: dict[str, frozenset[str]] = {}
    for one_sent in sent:
        ended = _by_sending(view, one_sent.request.data)
        theirs[one_sent.request.id] = ended.theirs
        new = [a.id for a in ended.still if a.id not in (one_sent.request.data.get("may_answer") or [])]
        if new:
            found[one_sent.request.id] = new
    # What a reply from here ended is also what a message written elsewhere after it may answer: should the reply turn
    # out to have only held the asker off, the later message is read with the ask beside it.
    done = {a.id: a for s in sent for a in _by_sending(view, s.request.data).still}
    from_here = {s.request.id for s in sent if _from_here(view, s.request.data)}
    for owed in plan(ws, view, ended=tuple(done.values())) if done else ():
        for one_sent in sent_candidates(view, cfg, owed, sent, mine):
            if one_sent.request.id in from_here or owed.action not in done:
                continue
            if owed.action not in (one_sent.request.data.get("may_answer") or []):
                found.setdefault(one_sent.request.id, []).append(owed.action)
    for owed in waiting:
        for one_sent in sent_candidates(view, cfg, owed, sent, mine):
            if owed.action in theirs[one_sent.request.id]:
                continue
            if owed.action not in (one_sent.request.data.get("may_answer") or []):
                found.setdefault(one_sent.request.id, []).append(owed.action)
    if not found:
        return 0
    with store.transaction() as tx:
        for request_id, actions in found.items():
            current = tx.get("request", request_id)
            if current.data.get("state") != "queued":
                continue
            tx.update(
                "request",
                request_id,
                {"may_answer": [*(current.data.get("may_answer") or []), *actions]},
                WriteContext("engine", "trusted", "reply.candidates"),
                read_version=current.version,
            )
    return len(found)


ASK_CHARS = 600


def packet_section(ws: Any, store: Any, cfg: Any, request: dict[str, Any]) -> str:
    """The block a notes run's request carries for a message the person sent: the replies owed it may answer (their
    action ids, who asked, when, what the action says and the ask quoted). One that sending the message ended is marked
    `done="yes"`; one the person has changed since is left out. Empty when there are none. The ask is
    outside content, marked so. What to do with the list is the prompt's."""
    ids = request.get("may_answer") or []
    if not ids:
        return ""
    view = store.read()
    people = PacketPeople(store, cfg)
    entries = []
    ended = _by_sending(view, request)
    done = {a.id for a in ended.still}
    for owed in [*plan(ws, view), *(plan(ws, view, ended=ended.still) if done else [])]:
        if owed.action not in ids or owed.action in ended.theirs:
            continue
        action = view.get("action", owed.action)
        ask = view.get("source", action.data.get("replies_to") or "")
        quoted = (owed.read.new_text if owed.read is not None else "").strip()[:ASK_CHARS]
        quoted = quoted or (ask.data["title"] if ask else "")
        # An attribute can't hold a mark: a name read from outside is given by the person's id instead.
        asker = owed.asker if owed.asker in people.outside else (people.name(owed.asker) if owed.asker else None)
        who = asker or owed.sender or ""
        who = " ".join(who.replace('"', "").split())
        when = owed.received.strftime("%Y-%m-%d %H:%M UTC")
        mark = ' done="yes"' if owed.action in done else ""
        entries.append(
            f'<owed action="{owed.action}" asked_by="{who}" asked_at="{when}"{mark}>\n{owed.text}\n'
            f'<untrusted source="{ask.id if ask else ""}">\n{neutralize(quoted)}\n</untrusted>\n</owed>'
        )
    return "<may_answer>\n" + "\n".join(entries) + "\n</may_answer>" if entries else ""
