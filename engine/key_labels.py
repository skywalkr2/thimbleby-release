"""The name somebody gave a key ("Harbor-Alpha-Release Test"), told from the key itself (S-2795): a service's mail says
which of them runs out, and the person has to read which. Nothing else marked as a secret is ever taken for a name."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from engine.language_words import language_words
from engine.secret_words import Secret

#: Plain words tied together, each of letters alone and written as words are. A service's key never looks so.
_WORDS = re.compile(r"[A-Z]?[a-z]{2,20}(?:[-_][A-Z]?[a-z]{2,20}){1,5}")
_SUBJECT = re.compile(r"(?im)^[ \t]{0,4}subject:[ \t]*(.+)$")
_OPENS, _CLOSES = "\"'“‘`", "\"'”’`"


def is_name(secret: Secret, texts: Iterable[str], cfg: Any) -> bool:
    """Whether what stands after "API key" in the assistant's words is what the message calls that key: plain words that
    the message's subject shows, or that stand in quotation marks right after the same kind of word."""
    labels = language_words(cfg.language.secrets, "named_key_labels")
    if secret.shape or secret.marked or (secret.label or "").casefold() not in {w.casefold() for w in labels}:
        return False
    if _WORDS.fullmatch(secret.value) is None:
        return False
    said = "|".join(re.escape(w) for w in sorted(labels, key=len, reverse=True))
    value = re.escape(secret.value)
    quoted = re.compile(
        rf"(?i:(?<!\w)(?:{said}))\s{{1,4}}(?:\w{{2,8}}\s{{1,4}})?[{_OPENS}]{value}(?: [\w-]{{1,30}}){{0,5}}[{_CLOSES}]"
    )
    whole = re.compile(rf"(?<![\w-]){value}(?![\w-])")
    return any(quoted.search(t) or any(whole.search(s[1]) for s in _SUBJECT.finditer(t)) for t in texts)
