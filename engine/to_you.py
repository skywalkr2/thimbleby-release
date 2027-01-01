"""What the assistant wrote about the person, said to them (design 7.12). A stored fact, reason or lesson may name the
person, or call them "the user"; on their own screens it says "you". The record keeps its words, which others may read.
Only what is plainly about the person changes: a longer name that holds theirs, words between quotation marks, a
sentence about a name itself, and one where it can't be told who does what stay as they were written. A day written
year-month-day is written as the person's days are.

A plain function on text; the words it goes by are the language's (`language.to_you`)."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import cache
from typing import Any

from engine.language_words import language_words
from engine.written_dates import plain_dates

#: Words between quotation marks, which are somebody's own.
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”")
#: The same, single quotation marks too: an apostrophe inside a word opens and closes nothing.
_SAID = re.compile(rf"{_QUOTED.pattern}|(?<!\w)'(?:[^']|(?<=\w)'(?=\w))+'(?!\w)|‘(?:[^’]|(?<=\w)’(?=\w))+’(?!\w)")
#: The person speaking of themselves.
_ME = re.compile(r"(?<![\w'’@.-])(?:I|[Mm]e|[Mm]y|[Mm]ine|[Mm]yself)(?![\w@.-]*\w)")
#: The next word after a place in a text, "isn't" included.
_NEXT = re.compile(r"\s+([A-Za-z]+(?:n['’]t)?)(?![\w'’@-])")
#: Where a sentence ends: not after the letter that stands for a middle name.
_END = re.compile(r"(?<!\b[A-Z])[.!?](?=\s|$)")
_OWN = r"['’][sS]"
#: The name of a month or a weekday with its number: a capital that is nobody's name.
_DAY = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?"
    r"|Nov(?:ember)?|Dec(?:ember)?|(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)(?:days?)?)\b\.?(?: \d+)?"
)


#: "You" in a text, in each form, but not in "thank you".
_YOU = re.compile(
    r"(?<![\w@./-])(?<!thank )(yourself|yours|your|you(?:['’](?:re|ve|ll|d))?)(?![\w@/-]|\.\w|['’]\w)", re.I
)
#: The same words said by the person themselves; "you" alone is "me" or "I" by what follows.
_MINE = {"yourself": "myself", "yours": "mine", "your": "my"}
_SHORT = {"re": "I'm", "ve": "I've", "ll": "I'll", "d": "I'd"}
#: A verb that changes between "you" and "I".
_BE = {"are": "am", "were": "was", "aren't": "am not", "weren't": "wasn't"}


def _names(view: Any, pm: str | None) -> tuple[str, str]:
    """The person's full name, and their first name when nobody else on file has it."""
    me = view.get("person", pm) if pm else None
    if me is None:
        return "", ""
    full = " ".join(str(me.data["full_name"]).split())
    first = " ".join(str(me.data.get("first_name") or "").split()) or full.split(" ")[0]
    shared = any(
        p.id != pm and str(p.data.get("full_name") or "").split()[:1] == [first]
        for p in view.shared_mentioning("person", first)
    )
    return full, "" if shared else first


def _with_you(verb: str) -> str:
    """The form of a verb that goes with "you": "carries" is "carry"."""
    if verb.endswith("ies") and len(verb) > 4:
        return verb[:-3] + "y"
    return verb[:-2] if re.search(r"(?:ss|sh|ch|x|zz|o)es$", verb) else verb[:-1]


def speaker(view: Any, cfg: Any, pm: str | None = None) -> Callable[[str], str]:
    """What says a stored text to the person. Their name is read once, so a whole list is said with one speaker."""
    from engine.facts import TITLES
    from engine.sides import word

    if cfg is None:
        return lambda text: text
    pm = pm or cfg.workspace.user.person
    fmt = cfg.language.messages.date_format
    you, your = word(cfg, "fact.you"), word(cfg, "fact.your")
    lists = {
        name: {str(w).lower() for w in language_words(cfg.language.to_you, name)}
        for name in (
            "verbs",
            "how_often",
            "clause_words",
            "name_mentions",
            "everyday_names",
            "person_words",
            "after_person",
        )
    }
    verbs = dict(pair.split() for pair in lists["verbs"] if len(pair.split()) == 2)
    full, first = _names(view, pm)
    parts = full.split(" ")
    names = [re.escape(full)] if full else []
    if len(parts) > 1:
        names.append(rf"{re.escape(parts[0])}(?:\s+[A-Z]\.?)?\s+{re.escape(parts[-1])}")
    if first:
        names.append(re.escape(first))
    options = []
    if names:
        # A name typed in small letters is still theirs where "'s" follows it.
        options += [rf"(?:{'|'.join(names)})(?:{_OWN})?", rf"(?i:{'|'.join(names)}){_OWN}"]
    if lists["person_words"]:
        options.append(rf"(?i:{'|'.join(re.escape(w) for w in sorted(lists['person_words']))})(?:{_OWN})?")
    if not options:
        return lambda text: plain_dates(text, fmt)
    meant = re.compile(rf"(?<![\w@./-])(?:{'|'.join(options)})(?![\w@/-]|\.\w)")
    pairs = [str(w).lower().split() for w in language_words(cfg.language.to_you, "pronouns")]
    calls = {pair[0]: pair[1] for pair in pairs if len(pair) == 2}
    any_call = "|".join(map(re.escape, sorted(calls)))
    called_so = re.compile(rf"(?i)(?<![\w'’@.-])(?:{any_call})(?![\w'’@-])") if calls else None
    cut_short = re.compile(rf"(?i)(?<!\w)(?:{any_call})['’]")
    somebody = {str(w).lower() for w in language_words(cfg.language, "name_title_words")}
    somebody |= {str(w).lower() for w in language_words(cfg.language.to_you, "somebody_else")}

    @cache
    def things() -> list[str]:
        """The names of the organizations and projects on file: a capital in one is nobody else's name."""
        held = [str(r.data.get("name") or "") for kind in ("organization", "project") for r in view.list(kind)]
        return sorted((name for name in held if name), key=len, reverse=True)

    def names_somebody(text: str) -> bool:
        """Whether a part of a sentence may hold somebody else, whom "he" or "she" could then mean."""
        for name in things():
            text = text.replace(name, " ")
        text = _DAY.sub(" ", text)
        return bool(re.search(r"(?<!\w)[A-Z]\w", text)) or bool(
            {w.lower() for w in re.findall(r"\w+", text)} & somebody
        )

    def same_person(text: str, before: str) -> str:
        """The rest of a sentence whose subject became "you", with the words that still call them "he" or "she" said the
        same way; as it is when the sentence may hold somebody else, or when a verb after one of them can't be told."""
        if called_so is None or not called_so.search(text) or cut_short.search(text) or _QUOTED.search(text):
            return text
        opening = before[:1].lower() + before[1:]
        if called_so.search(before) or names_somebody(opening) or names_somebody(text):
            return text
        out, done = [], 0
        for found in called_so.finditer(text):
            start, end = found.span()
            said = found[0].lower()
            put, tail = calls[said], ""
            if "/" in put:  # one word for both: whose it is when a plain word follows
                after = _NEXT.match(text, end)
                whom, whose = put.split("/", 1)
                put = whom if after is None or after[1].lower() in lists["after_person"] else whose
            elif put == you:
                goes_on = followed(text, end, subject=True, generic=False)
                if goes_on is None:
                    return text
                end, tail = goes_on
            out += [text[done:start], put, tail]
            done = end
        return "".join([*out, text[done:]])

    of_a_name = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, sorted(lists['name_mentions'])))})(?!\w)", re.I)

    def followed(text: str, end: int, *, subject: bool, generic: bool) -> tuple[int, str] | None:
        """Where the words after "you" go on and what stands in between, its verb in the form "you" takes; None when it
        can't be told what the next word is there. `generic` says the name was a word such as "the user"."""
        between, at = "", end
        found = _NEXT.match(text, at)
        while found is not None and found[1].lower() in lists["how_often"]:
            between, at = between + found[0], found.end()
            found = _NEXT.match(text, at)
        if found is None:
            return at, between
        verb, gap = found[1], found[0][: found.start(1) - found.start()]
        if verb.lower() in verbs:
            return found.end(), between + gap + verbs[verb.lower()]
        if generic:  # "the user guide" is not about them
            plain = verb.lower() in lists["after_person"] or verb.endswith("ed")
            return (at, between) if plain else None
        if verb.endswith("s") and not verb.endswith("ss"):
            return (found.end(), between + gap + _with_you(verb)) if subject else None
        return at, between

    def say(text: str) -> str:
        text = plain_dates(text, fmt)
        quoted = [q.span() for q in _QUOTED.finditer(text)]
        ends = [0, *(e.end() for e in _END.finditer(text)), len(text)]
        out, done = [], 0
        for found in meant.finditer(text):
            start, end = found.span()
            if start < done or any(a <= start < b for a, b in quoted):
                continue
            if of_a_name.search(text, max(e for e in ends if e <= start), min(e for e in ends if e >= end)):
                continue
            owned = re.search(rf"{_OWN}$", found[0]) is not None
            called = found[0][:-2] if owned else found[0]
            generic = called.lower() in lists["person_words"]
            alone = not generic and " " not in called
            before = text[:start].rstrip()
            last = re.search(r"(\w+)(\.?)$", before)
            title = last is not None and last[1].casefold() in TITLES
            opens = not title and (not before or before[-1] in ".!?")
            # A first name is the person's only where it stands alone, not inside a longer name.
            if alone and (title or (not opens and last is not None and last[1][:1].isupper())):
                continue
            put, tail = your if owned else you, ""
            if not owned:
                after = _NEXT.match(text, end)
                if alone and (called.lower() in lists["everyday_names"] or (after and after[1][:1].isupper())):
                    continue
                if opens and text[end : end + 1] == ",":
                    continue  # who they are follows, and it may be somebody of the same name
                subject = opens or (last is not None and last[1].lower() in lists["clause_words"])
                goes_on = followed(text, end, subject=subject, generic=generic)
                if goes_on is None:
                    continue
                end, tail = goes_on
            out += [text[done:start], put[:1].upper() + put[1:] if opens else put, tail]
            done = end
            first_of = max(e for e in ends if e <= start)
            stop = min(e for e in ends if e >= end)
            if not owned and (opens or before[-1] == ",") and not meant.search(text, end, stop):
                out.append(same_person(text[end:stop], text[first_of:start].strip()))
                done = stop
        return "".join([*out, text[done:]])

    return say


def to_them(cfg: Any, text: str) -> str:
    """What the assistant wrote to the person, as the person says it to somebody else: "Send you the plan you asked
    for" is "Send me the plan I asked for". Words between quotation marks stay as they are."""
    lists = ("verbs", "own_verbs", "how_often", "clause_words", "after_person")
    words = {n: language_words(cfg.language.to_you, n) for n in lists}
    own = {w.lower() for w in words["own_verbs"]}
    # These read either way: "what you need" is the person's doing, "Let you have the keys" is done to them.
    either = {pair.split()[1].lower() for pair in words["verbs"] if len(pair.split()) == 2}
    either |= {w.lower() for w in words["how_often"]}
    opens_a_clause = {w.lower() for w in words["clause_words"]} - {"and"}  # "send Bob and you the plan"
    no_verb = {w.lower() for w in words["after_person"]}
    quoted = [q.span() for q in _SAID.finditer(text)]
    out, done = [], 0
    for found in _YOU.finditer(text):
        start, end = found.span()
        if any(a <= start < b for a, b in quoted) or found[1].isupper():  # "YOU" in capitals is a name
            continue
        said = found[1].lower().replace("’", "'")
        follows = _NEXT.match(text, end)
        verb = follows[1].lower().replace("’", "'") if follows else ""
        if said in _MINE:
            put = _MINE[said]
        elif "'" in said:
            put = _SHORT[said.split("'")[1]]
        elif (
            verb in own
            or verb.endswith("ed")
            or (verb in either and len(text[:start].split()) > 1)
            or (  # "once you confirm", not "confirm you Friday"
                verb
                and verb not in no_verb
                and not _DAY.match(text, follows.start(1))
                and _last_word(text[:start]) in opens_a_clause
            )
        ):
            put = "I"
            if verb in _BE:
                put, end = f"I {_BE[verb]}", follows.end() if follows else end
        else:
            put = "me"
        opens = found[1][:1].isupper()
        out += [text[done:start], put[:1].upper() + put[1:] if opens else put]
        done = end
    return "".join([*out, text[done:]])


def _last_word(text: str) -> str:
    found = re.search(r"(\w+)\s*$", text)
    return found[1].lower() if found else ""


def item_words(view: Any, cfg: Any, action: str, text: str) -> str:
    """A to-do's words as they go to somebody else in the person's name: turned round to the person's own voice when
    the assistant wrote them, and as they stand when the person did. Words that already say "me" or "my" are the
    person's voice as they are: their "you" is whoever reads them."""
    if any(m.start() not in _inside(text) and not _in_a_name(cfg, text, m) for m in _ME.finditer(text)):
        return text
    turned = to_them(cfg, text)
    # Who wrote it matters only for words that would change, so most requests never look it up.
    return text if turned == text or _typed(view, action, text) else turned


def _in_a_name(cfg: Any, text: str, found: re.Match[str]) -> bool:
    """Whether an "I" or a "My" is part of a name and nobody speaking: "part I of the report", "the My Garden book"."""
    after = re.match(r"\s+(\S+)", text[found.end() :])
    if found[0] == "I":  # a numeral stands after the word it counts, with no verb of its own
        nothing_done = {w.lower() for w in language_words(cfg.language.to_you, "after_person")}
        own = {w.lower() for w in language_words(cfg.language.to_you, "own_verbs")}
        follows = after[1].strip(".,;:!?)").lower() if after else ""
        ends = re.match(r"\s*(?:[.,;:!?)]|$)", text[found.end() :]) is not None
        return bool(re.search(r"\w\s+$", text[: found.start()])) and (ends or follows in nothing_done - own)
    return found[0][:1].isupper() and found.start() > 0 and after is not None and after[1][:1].isupper()


def _inside(text: str) -> set[int]:
    """The places in a text that stand between quotation marks."""
    return {at for q in _SAID.finditer(text) for at in range(*q.span())}


def _written_by(view: Any, action: str, text: str) -> dict[str, Any] | None:
    """The write that gave a to-do its words: its own last one, or for a repeating one the last among the times before
    it, since a next time only takes the words over."""
    item = view.get("action", action, include_deleted=True)
    chain = item.data.get("occurrence_of") if item is not None else None
    among = {action}
    if chain:
        among |= {chain, *(a.id for a in view.find("action", {"occurrence_of": chain}))}
    steps = [
        step
        for one in among
        for step in view.ledger(kind="action", record_id=one, fields=("text",))
        if step["op"] != "undo" and step["after"] == text and not (step["version"] == 1 and one != chain and chain)
    ]
    return max(steps, key=lambda s: s["seq"], default=None)


def _typed(view: Any, action: str, text: str) -> bool:
    """Whether the person typed a to-do's words. A step of the assistant's that they said yes to is written as theirs,
    and so are an Undo that brings older words back and the next time of a repeating to-do, which the app makes with
    the words it had when the person ends one; none of them makes the words their own."""
    if view.last_writers("action", ("text",)).get((action, "text")) != "pm":
        return False
    wrote = _written_by(view, action, text)
    if wrote is None or wrote["actor"] != "pm":
        return False
    # Every change is recorded by the app itself; only the assistant's has a run behind it.
    change = view.get("changeset", wrote["changeset"]) if wrote["changeset"] else None
    return change is None or not change.data.get("run")
