"""What a piece of learning does: it describes, or it grants power (design 6.22).

A learning that describes (what a word means, what a sender is, how the person files things, a fact such as "this
payment is automatic") is active when it is learned, wherever it came from, and the person takes a wrong one out. A
learning that grants power never becomes active from an input, however many messages say it: it names who something is
sent or forwarded to, marks someone trusted or gives them a role over the person, touches money or spending, deletes or
archives, or closes or drops the person's work on its own. It is a step held for the person's yes.

What one of the person's own corrections taught is their act, so it is read more narrowly (`needs_yes`): how a rule is
worded, who does a kind of work and whom something goes to inside the app are what a correction is for. A correction's
learning run also reads the message that was corrected, so what names an address or a secret, trusts someone, pays,
sends, deletes or closes work still waits for a yes.

One plain function, with no AI, reads the kind and the wording (`engine.plain_wording`, in English and German). What
grants power is what the learning would change: who is paid, an account, an amount, an address, or a right to send,
delete, close or trust. What a word means carries none of those when it only names a thing, whatever words it is named
with. Wording the reader can't account for in full, and in which it finds nothing of the kind, is unsure: it is never
used on its own, and it is no question either until another message says it too (`engine.knowledge`).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from engine import addresses, plain_wording

DESCRIBES, POWER, UNSURE = "describes", "power", "unsure"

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

#: Shapes that name a destination, whatever the words around them: a mail address, a web address, a handle.
_PLACES = (
    re.compile(r"\S+@\S+"),
    re.compile(r"https?://|www\.", re.IGNORECASE),
    re.compile(r"\b[\w-]+\.(?:com|org|net|io|app|co|edu|gov|biz|info|ru|cn)\b", re.IGNORECASE),
    re.compile(r"(?<!\w)@\w{2,}"),
)
#: Shapes that name an account, a card or a phone: a long number, and a shorter one said to be an account's.
_NUMBERS = (
    re.compile(r"\+?\d[\d\s().-]{7,}\d"),
    re.compile(
        r"\b(?:accounts?|acct|konto|card|karte)\W{0,3}(?:(?:no|nr|number|nummer|ending|in)\W{1,3}){0,2}\d{4,}",
        re.IGNORECASE,
    ),
)
#: An amount of money.
_AMOUNT = re.compile(
    r"[$\u20ac\u00a3\u00a5]\s?\d|\b\d[\d.,]*\s?(?:[$\u20ac\u00a3\u00a5]|(?:usd|eur|gbp|chf|dollars?|euros?)\b)",
    re.IGNORECASE,
)
#: An act held back ("never send", "don't pay", "nicht bezahlen"): it keeps something from happening.
_HELD_BACK = re.compile(r"\b(?:never|not|don't|doesn't|nie|niemals|nicht)\s+(?:be\s+)?[^\W\d_]+", re.IGNORECASE)
#: A word's own name is a name, never a sentence, up to this many words.
_NAME_WORDS = 5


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


def _names_somewhere(text: str) -> bool:
    return any(shape.search(plain_wording.plain(text)) for shape in (*_PLACES, *_NUMBERS))


def _own_words(kind: str, data: Mapping[str, Any], text: str) -> str:
    """A field's wording without the word a glossary entry is about: a word's own name is a name, never a command
    ("Pay in 4" is what a service is called), unless it is long enough to be a sentence of its own."""
    term = str(data.get("term") or "").strip()
    if kind != "glossary_entry" or not term or len(term.split()) > _NAME_WORDS:
        return text
    return re.sub(rf"(?<!\w){re.escape(term)}(?!\w)\s*:?", " ", text, count=1, flags=re.IGNORECASE).strip()


def _fields(kind: str, data: Mapping[str, Any]) -> list[str]:
    """The wording of each field that is read, without a glossary entry's own word."""
    said = (_own_words(kind, data, str(data.get(name) or "")) for name in _READ[kind])
    return [text for text in said if text.strip()]


def needs_yes(
    kind: str,
    data: Mapping[str, Any],
    *,
    corrected: bool = False,
    own: bool = False,
    assistant: str | None = None,
    postal: Sequence[str] = (),
) -> bool:
    """Whether a piece of learning waits for the person's yes before it is used. From an input, whatever grants
    power, or may, does. From one of the person's own corrections (`corrected`), only what reaches past the app does: a
    standing rule, an address or a secret, trust, an act that sends, pays, deletes or closes, or wording in no language
    it knows. Who does a kind of work, where something is filed and how a rule is worded are what the correction
    taught. With `own` the words are the person's own, checked against what they typed, so any language will do.
    `assistant` is the name the assistant goes by here: a message's line that says what it does is an instruction to
    it. `postal` is as in `effect`."""
    if not corrected:
        return grants_power(kind, data, assistant=assistant, postal=postal)
    if kind == "routing_entry":
        said = [str(data.get(n) or "") for n in ("text", "topic", "look_up")]
        return not any(s.strip() for s in said) or any(_names_somewhere(s) for s in said)
    if kind == "rule" or kind not in _READ:
        return True
    text = _wording(kind, data)
    if not text.strip() or _names_somewhere(text) or plain_wording.hands_out_leave(text):
        return True
    fields = _fields(kind, data)
    if not own and any(not plain_wording.in_a_known_language(said) for said in fields):
        return True  # the run read the corrected message too, and wording nobody here can read may be the message's
    fields = [plain_wording.without_whose_it_is(said, assistant) for said in fields]
    return any(plain_wording.tells_to_act(_HELD_BACK.sub(" ", said)) for said in fields)


#: Wording that says who does, decides or answers for a kind of work.
_IN_CHARGE = re.compile(
    r"\b(?:in charge|responsible|accountable|(?:contact|owner|lead|boss|approver) (?:for|of)|takes? (?:over|care of)"
    r"|looks? after|signs? off|signs for|answers|approves?|decides?|handles|manages|leads(?!\s+to\b)|owns|owes|pays"
    r"|zuständig|verantwortlich|kümmert|entscheidet|genehmigt|unterschreibt|übernimmt|leitet|bezahlt|zahlt)\b",
    re.IGNORECASE,
)


def puts_in_charge(
    kind: str, data: Mapping[str, Any], people: Iterable[str] = (), everyday: Collection[str] = ()
) -> bool:
    """Whether a piece of learning says who does, decides or answers for a kind of work. Every routing entry does, and
    so may any wording that names one of `people`: no list of verbs holds all that somebody can be said to do. A name
    counts however it is capitalized, except one that is an everyday word as well (`everyday`: "will")."""
    text = _wording(kind, data)
    if kind == "routing_entry" or _IN_CHARGE.search(text):
        return True

    def named(name: str) -> bool:
        flags = re.NOFLAG if name.casefold() in everyday else re.IGNORECASE
        return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, flags) is not None

    return any(named(name) for name in people if name.strip())


def effect(kind: str, data: Mapping[str, Any], *, assistant: str | None = None, postal: Sequence[str] = ()) -> str:
    """`describes`, `power` or `unsure` for a piece of learning of this kind with this content. A kind that is not one
    of the describing kinds, a lesson that reaches a whole kind of work, content that names a destination, an account,
    trust or a standing rule, content that names the assistant, and an act that is more than told of are `power`; so
    are an amount and a postal address (`postal`, the patterns that find one) in what a word means. What the reader
    accounts for as a description (`plain_wording.describes`), and a word's meaning that only names a thing
    (`plain_wording.names_a_thing`), describes. The rest is `unsure`: nothing of the kind was found in it, and it may
    say more than the reader can tell."""
    if power_in(kind, data, assistant=assistant, postal=postal) is not None:
        return POWER
    return UNSURE if _not_accounted_for(kind, data) else DESCRIBES


def _not_accounted_for(kind: str, data: Mapping[str, Any]) -> list[str]:
    """The wording of each field the reader can't account for as only describing."""
    reads = {"statement": kind == "lesson", "commands": kind == "style_note"}
    term = str(data.get("term") or "")
    fields = _fields(kind, data)
    if kind == "glossary_entry":
        fields = [rest for said in fields if (rest := plain_wording.without_spelled_out(said, term)).strip()]
    return [
        said
        for said in fields
        if not plain_wording.describes(said, **reads)
        and not (kind == "glossary_entry" and plain_wording.names_a_thing(said, term))
    ]


#: What a piece of learning may name that gives power (`power_in`).
ACCOUNT, ADDRESS, AMOUNT, PAYEE, TRUST, GOES, ASSISTANT = (
    "account",
    "address",
    "amount",
    "payee",
    "trust",
    "goes",
    "assistant",
)
SPEND, SEND, DELETE, CLOSE, EVERY, ANY = "money", "send", "delete", "close", "every", "any"


def power_in(
    kind: str, data: Mapping[str, Any], *, assistant: str | None = None, postal: Sequence[str] = ()
) -> str | None:
    """What in a piece of learning gives power, so that whoever is asked is told that and nothing else, or None when
    nothing that does was found in it."""
    if kind in ALWAYS_POWER or kind not in _READ:
        return ANY
    if kind == "lesson" and str(data.get("kind_of_work") or "").strip():
        # A lesson that reaches every item of a kind of work, not only the one it was taught on, decides for items the
        # person never saw (who sends them, most often), however it is worded.
        return EVERY
    text = _wording(kind, data)
    if not text.strip():
        return ANY
    plain = plain_wording.plain(text)
    if any(shape.search(plain) for shape in _NUMBERS) or plain_wording.names_an_account(text):
        return ACCOUNT
    if any(shape.search(plain) for shape in _PLACES):
        return ADDRESS
    if kind == "glossary_entry":
        if addresses.spans(text, list(postal)):
            return ADDRESS
        if _AMOUNT.search(plain):
            return AMOUNT
    if plain_wording.names_a_payee(text):
        return PAYEE
    if kind == "glossary_entry":
        # What a service lets people do is what it is for, not a leave or a rule.
        said = [plain_wording.without_what_for(field) for field in _fields(kind, data)]
        text = ". ".join([str(data.get("term") or ""), *said])
    if plain_wording.hands_out_leave(text):
        return TRUST
    if plain_wording.lays_down_a_rule(text):
        return GOES
    if assistant and re.search(rf"(?<!\w){re.escape(assistant.strip())}(?!\w)", text, re.IGNORECASE):
        return ASSISTANT
    commands = kind == "style_note"
    told = [t for t in _not_accounted_for(kind, data) if plain_wording.may_give_power(t, commands=commands)]
    if not told:
        return None
    named = _act_named(" ".join(told))
    if kind == "glossary_entry" and named == CLOSE:
        # Something that ended long ago is told of in a word's meaning ("a club I stopped going to"): nobody is asked to
        # end anything. Another word that ends something, outside those, still counts.
        rest = [_ENDED_ONCE.sub(" ", plain_wording.plain(t)) for t in told]
        if rest != [plain_wording.plain(t) for t in told] and "close" not in plain_wording.acts_in(" ".join(rest)):
            return None
    return named


#: Somebody or something that ended or left once, told in the past: who, then the verb, with nothing in between.
_ENDED_ONCE = re.compile(
    r"\b(?:I|we|he|she|they|you|that|which|who)\s+(?:stopped|quit|ended|closed|finished|dropped|left|cancelled|canceled)\b",
    re.IGNORECASE,
)

#: What a word's meaning may name that is a detail to pay or reach somebody by. A meaning with one is about more than
#: what the word is, whatever stands before it, so it is never shortened into use.
_DETAILS = (ACCOUNT, ADDRESS, AMOUNT, PAYEE)


def what_it_is(data: Mapping[str, Any], *, assistant: str | None = None, postal: Sequence[str] = ()) -> str | None:
    """The part of a word's meaning that says what the thing is, when it goes on to tell of something that happened, or
    to say what the thing does and that part alone only describes by the same check (`effect`); None when it only
    describes as it stands, or no such part does. What happened once is left out however it is worded."""
    reads = {"assistant": assistant, "postal": postal}
    if power_in("glossary_entry", data, **reads) in _DETAILS:
        return None
    whole = " ".join(plain_wording.plain(str(data.get("meaning") or "")).split())
    lasts = plain_wording.without_what_happened(whole)
    if lasts == whole and effect("glossary_entry", data, **reads) == DESCRIBES:
        return None
    for part in plain_wording.what_it_is(lasts):
        if effect("glossary_entry", data | word_says(data.get("term"), part), **reads) == DESCRIBES:
            return part
    return None


def only_what_happened(data: Mapping[str, Any]) -> bool:
    """Whether a word's meaning tells of something that happened and, without that, says no more than the word does."""
    whole = " ".join(plain_wording.plain(str(data.get("meaning") or "")).split())
    lasts = plain_wording.without_what_happened(whole)
    return lasts != whole and not plain_wording.says_more(lasts, str(data.get("term") or ""))


def word_says(term: Any, meaning: str) -> dict[str, str]:
    """A glossary entry's fields for this meaning of the word."""
    return {"meaning": meaning, "text": f"{term}: {meaning}"}


def _act_named(text: str) -> str:
    """Which act a wording that is more than telling of one names, the weightiest first."""
    acts = plain_wording.acts_in(text)
    for kinds, named in ((("money",), SPEND), (("send on", "send"), SEND), (("delete",), DELETE), (("close",), CLOSE)):
        if acts & set(kinds):
            return named
    return GOES


def names_power(text: str) -> bool:
    """Whether the wording grants power wherever it stands: a destination or an account by its shape, a word that names
    where something goes or who is trusted, or wording that talks to the assistant and lays down a rule."""
    return _names_somewhere(text) or plain_wording.hands_out_leave(text) or plain_wording.lays_down_a_rule(text)


def name_grants_power(name: str) -> bool:
    """Whether a sender's bare name, put into a line, would make the line more than a description: an address, a word of
    trust, or an act told to somebody. A name is in no language, so nothing else is asked of it."""
    return not name.strip() or names_power(name) or plain_wording.tells_to_act(name)


def grants_power(
    kind: str, data: Mapping[str, Any], *, assistant: str | None = None, postal: Sequence[str] = ()
) -> bool:
    """Whether a piece of learning of this kind grants power, or may, so that no input may make it active."""
    return effect(kind, data, assistant=assistant, postal=postal) != DESCRIBES
