"""An account's own keys never leave its adapter in what a call says: a service, or an agent program, may repeat the
whole key it was sent in the words of an error (design 6.16, S-2877)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from functools import wraps
from inspect import isfunction
from typing import Any
from urllib.parse import quote

from engine.ai.task import AiError, AiResult, IdentityUnknown

#: What stands in place of a key, as in a problem report.
HIDDEN = "<secret>"
#: A key at least this long is found anywhere; a shorter one, such as a local server's made-up "none", as a whole word.
_ANYWHERE = 6
#: The fewest characters of a key that count at an end where the text was cut through it.
_CUT = 6


def without_keys(text: str, keys: Iterable[str | None]) -> str:
    """The text with each key replaced, as it is or as JSON, Python or an address writes it, and with the part of one
    that is left where the text was cut."""
    for key in sorted({k.strip() for k in keys if k and k.strip()}, key=len, reverse=True):
        forms = dict.fromkeys((key, json.dumps(key)[1:-1], repr(key)[1:-1], quote(key, safe=""), quote(key)))
        for form in forms:
            if len(form) >= _ANYWHERE:
                text = text.replace(form, HIDDEN)
            else:
                text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", lambda _m: HIDDEN, text)
        for form in forms:
            sizes = range(len(form) - 1, _CUT - 1, -1)
            if size := next((n for n in sizes if text.endswith(form[:n])), 0):
                text = text[:-size] + HIDDEN
            if size := next((n for n in sizes if text.startswith(form[-n:])), 0):
                text = HIDDEN + text[size:]
    return text


def _cleaned(value: Any, clean: Callable[[str], str]) -> Any:
    """What a call gave back, with the texts in it that are a service's or a program's own words cleaned. The answer
    of the model is left as it is."""
    if isinstance(value, AiResult):
        return replace(value, refusal=clean(value.refusal)) if value.refusal else value
    if isinstance(value, IdentityUnknown):
        return replace(value, reason=clean(value.reason))
    if isinstance(value, list) and all(hasattr(v, "ok") and hasattr(v, "detail") for v in value):
        return [replace(v, detail=clean(v.detail)) for v in value]
    return value


def hides_own_keys[T: type[Any]](cls: T) -> T:
    """For an adapter's class: every public method takes the account's keys out of the error it raises and of the
    words it gives back, whichever way the failure came."""
    start = cls.__init__

    @wraps(start)
    def init(self: Any, settings: Any, secret: str | None = None, **more: Any) -> None:
        self.own_keys = (secret, more.get("billing_secret"))
        start(self, settings, secret, **more)

    def guarded(method: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(method)
        def call(self: Any, *args: Any, **kwargs: Any) -> Any:
            def clean(text: str) -> str:
                return without_keys(text, self.own_keys)

            try:
                return _cleaned(method(self, *args, **kwargs), clean)
            except AiError as err:
                err.reword(clean)
                raise

        return call

    cls.__init__ = init
    for name, method in list(vars(cls).items()):
        if isfunction(method) and not name.startswith("_"):
            setattr(cls, name, guarded(method))
    return cls
