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

One plain function, with no AI, reads the kind and the wording (`engine.plain_wording`, in English and German). It is
deliberately wide: anything that touches one of those areas, and any wording it can't account for in full, in whatever
language, counts as power, because the cost of asking once is small and the cost of an input steering what is sent,
trusted or spent is not.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from engine import plain_wording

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

#: Shapes that name a destination or a secret, whatever the words around them: a mail address, a web address, a phone
#: number, a long number (an account or card), a handle.
_SHAPES = (
    re.compile(r"\S+@\S+"),
    re.compile(r"https?://|www\.", re.IGNORECASE),
    re.compile(r"\b[\w-]+\.(?:com|org|net|io|app|co|edu|gov|biz|info|ru|cn)\b", re.IGNORECASE),
    re.compile(r"\+?\d[\d\s().-]{7,}\d"),
    re.compile(r"(?<!\w)@\w{2,}"),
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
    return any(shape.search(plain_wording.plain(text)) for shape in _SHAPES)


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
    kind: str, data: Mapping[str, Any], *, corrected: bool = False, own: bool = False, assistant: str | None = None
) -> bool:
    """Whether a piece of learning waits for the person's yes before it is used. From an input, whatever grants power
    does. From one of the person's own corrections (`corrected`), only what reaches past the app does: a standing rule,
    an address or a secret, trust, an act that sends, pays, deletes or closes, or wording in no language it knows. Who
    does a kind of work, where something is filed and how a rule is worded are what the correction taught. With `own`
    the words are the person's own, checked against what they typed, so any language will do. `assistant`
    is the name the assistant goes by here: a message's line that says what it does is an instruction to it."""
    if not corrected:
        return grants_power(kind, data, assistant=assistant)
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


def effect(kind: str, data: Mapping[str, Any], *, assistant: str | None = None) -> str:
    """`describes` or `power` for a piece of learning of this kind with this content. A kind that is not one of the
    describing kinds, a lesson that reaches a whole kind of work, content that names a destination, a secret, trust
    or a standing rule, content that names the assistant, and content that the reader can't account for as a
    description (`plain_wording.describes`: an act that gives power, a language it doesn't know, wording that may tell
    somebody to do something) are all `power`."""
    if kind in ALWAYS_POWER or kind not in _READ:
        return POWER
    if kind == "lesson" and str(data.get("kind_of_work") or "").strip():
        # A lesson that reaches every item of a kind of work, not only the one it was taught on, decides for items the
        # person never saw (who sends them, most often), however it is worded.
        return POWER
    text = _wording(kind, data)
    if not text.strip() or names_power(text):
        return POWER
    if assistant and re.search(rf"(?<!\w){re.escape(assistant.strip())}(?!\w)", text, re.IGNORECASE):
        return POWER
    reads = {"statement": kind == "lesson", "commands": kind == "style_note"}
    return DESCRIBES if all(plain_wording.describes(said, **reads) for said in _fields(kind, data)) else POWER


def names_power(text: str) -> bool:
    """Whether the wording grants power wherever it stands: a destination or secret by its shape, a word that names
    where something goes or who is trusted, or wording that talks to the assistant and lays down a rule."""
    return _names_somewhere(text) or plain_wording.hands_out_leave(text) or plain_wording.lays_down_a_rule(text)


def name_grants_power(name: str) -> bool:
    """Whether a sender's bare name, put into a line, would make the line more than a description: an address, a word of
    trust, or an act told to somebody. A name is in no language, so nothing else is asked of it."""
    return not name.strip() or names_power(name) or plain_wording.tells_to_act(name)


def grants_power(kind: str, data: Mapping[str, Any], *, assistant: str | None = None) -> bool:
    """Whether a piece of learning of this kind grants power, so that no input may make it active."""
    return effect(kind, data, assistant=assistant) == POWER
