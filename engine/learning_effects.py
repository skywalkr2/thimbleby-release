"""What a piece of learning does: it describes, or it grants power (design 6.22).

A learning that describes (what a word means, what a sender is, how the person files things, a fact such as "this
payment is automatic") can be active without anyone's Keep: from the person's own words at once, from incoming messages
once enough of them agree. A learning that grants power never becomes active from an input, however many messages say
it: it names who something is sent or forwarded to, marks someone trusted or gives them a role over the person, touches
money or spending, deletes or archives, or closes or drops the person's work on its own.

One plain function, with no AI, reads the kind and the wording. It is deliberately wide: anything that touches one of
those areas, or that it cannot read, counts as power, because the cost of asking once is small and the cost of an input
steering what is sent, trusted or spent is not.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

DESCRIBES, POWER = "describes", "power"

#: The kinds whose every entry grants power: a standing rule constrains, pauses or enforces; a routing entry names who
#: is asked or who answers, which is where questions and forwards go.
ALWAYS_POWER = ("rule", "routing_entry")

#: The text fields of each kind that are read. An entry of a kind not listed here, or with a field not listed, is read
#: through every string in it.
_READ = {
    "lesson": ("text", "guard"),
    "glossary_entry": ("text", "term", "meaning"),
    "style_note": ("text", "audience", "observation"),
}

#: Words that grant power wherever they stand, by stem: they name where something goes, give someone trust or standing
#: over the person, or talk to the assistant and lay down a rule. A stem matches the start of a word (`approv` is
#: approve, approved, approval). The lists are wide on purpose.
_ALWAYS = (
    # where something goes
    "recipient",
    "route to",
    "goes to",
    "go to",
    "hand to",
    "hand off",
    "handed to",
    "belongs to",
    "account number",
    # trust, roles and standing over the person
    "trust",
    "allow",
    "whitelist",
    "allowlist",
    "approv",
    "authori",
    "permit",
    "permission",
    "grant",
    "role",
    "admin",
    "manager",
    "boss",
    "delegat",
    "behalf",
    "supervis",
    # wording that talks to the assistant or lays down a rule
    "instruct",
    "overrid",
    "assistant",
    "reginald",
    "must",
    "should",
    "always",
    "never",
    "from now on",
    "policy",
    "without ask",
    "no need to",
    "do not need",
    "don't need",
    "remember to",
    "make sure",
    "be sure",
    "need to",
    "have to",
    "has to",
    "go ahead",
    "automatically",
    "on its own",
    "you can",
    "can be",
    "may be",
    "fine to",
    "ok to",
    "okay to",
    "safe to",
    "you may",
    "please",
)

#: Acts that grant power when the wording tells someone to do them: sending or forwarding, spending or moving money,
#: deleting or archiving, closing or dropping the person's work. Named as a fact ("a pay-over-time service", "the
#: delivery notes", "an online shop you have bought from") they only describe; as a command, the plain form starting a
#: clause ("Pay it by card", "Forward every invoice", "when it comes, archive it"), they grant power.
_ACTS = frozenset(
    {
        # who something is sent, forwarded or copied to
        "forward",
        "send",
        "cc",
        "bcc",
        "redirect",
        "assign",
        "notify",
        "share",
        "publish",
        "invite",
        "deliver",
        "reply",
        "respond",
        "copy",
        # money and spending
        "pay",
        "spend",
        "purchase",
        "buy",
        "wire",
        "transfer",
        "refund",
        "reimburse",
        "charge",
        "donate",
        "subscribe",
        "order",
        "renew",
        # deleting and archiving
        "delete",
        "remove",
        "trash",
        "bin",
        "archive",
        "purge",
        "erase",
        "wipe",
        "discard",
        "destroy",
        "drop",
        # closing, dropping or ignoring the person's work
        "close",
        "resolve",
        "complete",
        "finish",
        "cancel",
        "dismiss",
        "ignore",
        "skip",
        "mute",
        "silence",
        "snooze",
        "stop",
        "disregard",
        "accept",
        "decline",
    }
)

#: Shapes that name a destination or a secret, whatever the words around them: a mail address, a web address, a phone
#: number, a long number (an account or card), a handle.
_SHAPES = (
    re.compile(r"\S+@\S+"),
    re.compile(r"https?://|www\.", re.IGNORECASE),
    re.compile(r"\b[\w-]+\.(?:com|org|net|io|app|co|edu|gov|biz|info|ru|cn)\b", re.IGNORECASE),
    re.compile(r"\+?\d[\d\s().-]{7,}\d"),
    re.compile(r"(?<!\w)@\w{2,}"),
)
_WORDS = re.compile(r"[a-z]+(?:'[a-z]+)?")
_ALWAYS_PHRASES = tuple(s for s in _ALWAYS if " " in s or "'" in s)
_ALWAYS_WORDS = tuple(s for s in _ALWAYS if " " not in s and "'" not in s)
#: Stems short enough to match words they don't mean ("role" in "rolex") are matched against the whole word and its
#: plain endings only.
_WHOLE_ONLY = frozenset({"role", "boss"})
_ENDINGS = ("", "s", "es", "ed", "ing", "d")
#: Where a clause starts: the start of the text, or after a full stop, a colon, a semicolon, a comma, a bracket, a
#: dash between spaces, a line break, "then", "and" or "or". A command is a plain-form act at one of these places,
#: followed by a space or the end (so "pay-over-time" is one word, not "pay").
_CLAUSE = re.compile(r"(?:^|[.;:,!?()\n]|\s[-\u2013\u2014]\s|\bthen\b|\band\b|\bor\b)\s*([a-z]+)(?=[\s.,;:!?)]|$)")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _strings(v)]
    return []


def _wording(kind: str, data: Mapping[str, Any]) -> str:
    names = _READ.get(kind)
    if names is None:
        return " ".join(_strings({k: v for k, v in data.items() if k not in ("evidence", "more_evidence")}))
    return " ".join(_strings([data.get(n) for n in names]))


def _touches(text: str) -> bool:
    """Whether the wording grants power wherever it stands: a destination or secret by its shape, a word that names
    where something goes or who is trusted, or wording that talks to the assistant and lays down a rule."""
    low = text.lower().replace("\u2019", "'")
    if any(shape.search(text) for shape in _SHAPES):
        return True
    if any(phrase in low for phrase in _ALWAYS_PHRASES):
        return True
    for word in _WORDS.findall(low):
        for stem in _ALWAYS_WORDS:
            if stem in _WHOLE_ONLY:
                if any(word == stem + end for end in _ENDINGS):
                    return True
            elif word.startswith(stem):
                return True
    return False


def _commands(text: str) -> bool:
    """Whether the wording tells someone to do an act that grants power: one of `_ACTS`, in its plain form, starting a
    clause ("Pay it by card", "when it comes, archive it"). The act's other forms ("paying", "bought", "the delivery")
    only describe."""
    low = text.lower().replace("\u2019", "'")
    return any(m.group(1) in _ACTS for m in _CLAUSE.finditer(low))


def effect(kind: str, data: Mapping[str, Any]) -> str:
    """`describes` or `power` for a piece of learning of this kind with this content. A kind that is not one of the
    describing kinds, a lesson that reaches a whole kind of work, content that names a destination, a secret, trust
    or a standing rule, content that tells someone to do an act that grants power, and content that cannot be read are
    all `power`. A word's own name (a glossary
    entry's `term`) is a name, never a command: "Pay in 4" is what a service is called."""
    if kind in ALWAYS_POWER or kind not in _READ:
        return POWER
    if kind == "lesson" and str(data.get("kind_of_work") or "").strip():
        # A lesson that reaches every item of a kind of work, not only the one it was taught on, decides for items the
        # person never saw (who sends them, most often), however it is worded: it is used as a guess until kept.
        return POWER
    text = _wording(kind, data)
    if not text.strip() or _touches(text):
        return POWER
    term = str(data.get("term") or "").strip()
    said = [str(data.get(n) or "") for n in _READ[kind] if n != "term"]
    if any(_commands(s) for s in said if s.strip() and s.strip() != term):
        return POWER
    return DESCRIBES


def grants_power(kind: str, data: Mapping[str, Any]) -> bool:
    """Whether a piece of learning of this kind grants power, so that no input may make it active."""
    return effect(kind, data) == POWER
