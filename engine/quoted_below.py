"""Words that stand only in the message quoted below what somebody wrote: they are the quoted writer's, whoever sent
the mail they are in (design 6.7)."""

from __future__ import annotations

import re
from typing import Any

from engine.cleaning import normalize
from engine.quoted_words import in_whole_words
from engine.reply_split import handed_in, split_message

_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_MARKS = re.compile(r"^[\s>]+")


def quoted_history(body: str) -> str:
    """A message's quoted earlier messages as comparable text: line marks (">") removed, case, quotes and spacing
    normalized, so a quote matches however a mail program wrapped or marked it."""
    lines = (_MARKS.sub("", line) for line in split_message(body).quoted.splitlines())
    return normalize(" ".join(line for line in lines if line))


def only_below(quote: str, own: str, below: str) -> bool:
    """Whether a quote stands in the quoted part and not in what its sender wrote."""
    return in_whole_words(quote, below) and not in_whole_words(quote, own)


def _body(text: str) -> str:
    from engine import reply_lines

    head = reply_lines.leading_headers(text)
    return head[1] if head is not None else handed_in(text)


def stands_only_below(quote: str, text: str) -> bool:
    """Whether a quote from a saved message stands only in what it quotes, not in what its sender wrote."""
    body = _body(text)
    below = quoted_history(body)
    return bool(below) and only_below(quote, split_message(body).new, below)


def quoted_writer(view: Any, quote: str, text: str) -> str | None:
    """The person on file who wrote words a message quotes: whose address the nearest line that opens a message, above
    the words, holds. None when no line says, or it is nobody on file; and when the quoted lines aren't marked as
    quoted (">"), since somebody may have typed an answer between them, and nothing shows which words are whose."""
    from engine.contacts import all_values

    known = {v.casefold(): p.id for p in view.list("person") for v in all_values(p.data.get("how_to_reach"))}
    above: list[str] = []
    found: str | None = None
    for line in split_message(_body(text)).quoted.splitlines():
        plain = _MARKS.sub("", line).strip()
        address = _ADDRESS.search(plain)
        if address and (plain.endswith(":") or plain.lower().startswith(("from:", "von:", "de:"))):
            above, found = [], known.get(address.group(0).casefold())
            continue
        above.append(plain)
        if in_whole_words(quote, normalize(" ".join(above))):
            return found if line.lstrip().startswith(">") else None
    return None
