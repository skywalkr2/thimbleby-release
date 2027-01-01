"""What a step beside an answer may rest on (design 6.25). A question is answered and changes nothing by itself: what
was found for it, and what is saved here and was sent with it, backs the answer alone. A step rests on words the person
typed, and on ones that do more than ask."""

from __future__ import annotations

import re
from typing import Any

from engine import typed_note
from engine.cleaning import normalize
from engine.language_words import language_words
from engine.quoted_words import in_whole_words

#: The check on a step of an answer that rests on something else: sent back once, then it waits for the person.
CHECK = "step-not-asked"
#: Why a step waits, as the wording the person reads: nothing they typed is about it, they only asked about it, or they
#: asked for it in an earlier message of the same conversation.
NOT_ASKED, ONLY_ASKED, ASKED_EARLIER = "ask.not_asked", "ask.only_asked", "ask.asked_earlier"
#: What the assistant is told with each.
GUIDANCE = {
    NOT_ASKED: "A question changes nothing by itself, whatever was found or is saved here. Leave the step out; or, "
    "when the person's own typed words ask for it, quote those words.",
    ONLY_ASKED: "The person's words ask about this. Leave the step out when they only want to know; keep it as it is "
    "when they ask for it to be done, and it waits for their yes.",
    ASKED_EARLIER: "The person asked for this in an earlier message, not in this one. Leave the step out when it was "
    "done or answered then; keep it as it is when it is still wanted, and it waits for their yes.",
}
#: The records whose steps need words that ask for them: a question about one never ends, rewords or makes it.
_THEIR_WORK = ("action", "question")


def on_their_work(op: Any) -> bool:
    """Whether a step is on a to-do or a question, or makes one."""
    return op.op.split(".")[0] in _THEIR_WORK or getattr(op, "kind", None) in _THEIR_WORK


def only_asks(quote: str, typed: str, language: Any) -> bool:
    """Whether each sentence of what the person typed that the quote is from only asks something: it ends in a question
    mark, or opens with a word that asks, and asks for nothing to be done. "Can you close it?" does ask for that;
    "Can you tell me how it stands?" doesn't."""
    around = [s for s in typed_note.sentences(typed) if in_whole_words(quote, s) or in_whole_words(s, quote)]
    return bool(around) and all(_only_asks(s, language) for s in around)


def asks_for(typed: str, language: Any) -> str:
    """The sentences of what the person typed that do more than ask."""
    return "\n".join(s for s in typed_note.sentences(typed) if not _only_asks(s, language))


def _only_asks(sentence: str, language: Any) -> bool:
    said = normalize(sentence).strip(" -*([\"')]")
    wanted = [w for lead in language_words(language, "ask_lead_words") if (w := _next_word(lead, said))]
    if wanted:
        return all(w in language_words(language, "asking_words") for w in wanted)
    if said.endswith(tuple(m for m in language_words(language, "question_marks") if m)):
        return True
    # "When you can, add it" opens like a question and isn't one: only a clause that runs to the end is.
    words = language_words(language, "question_words")
    opens = [*words.get("ask", ()), *words.get("open", ())]
    return "," not in said and any(re.match(rf"{re.escape(normalize(w))}(?!\w)", said) for w in opens if w)


def _next_word(lead: str, said: str) -> str | None:
    """The word after a lead ("can you", "please"), past a second one: what the person asks to be done."""
    found = re.search(rf"(?<!\w){re.escape(normalize(lead))}\s+(?:please\s+)?(\w+)", said)
    return found.group(1) if found is not None else None
