"""Read-only copies of records, for the tests' frozen mode.

A record the store hands to every caller of one read scope (`Tx.shared_list`) or keeps across requests is shared, so no
caller may change it. With the frozen mode on (`FREEZE_SHARED`, set by the test run), such a record's fields are
dictionaries and lists that refuse every change, so a caller that writes to one fails at the line that does it. With it
off (the default) nothing is copied and nothing is checked."""

from __future__ import annotations

import copy
import os
from typing import Any

#: Whether shared records refuse changes. A test run turns it on; a person's run leaves it off.
FREEZE_SHARED = os.environ.get("THIMBLEBY_FREEZE_SHARED") == "1"


class SharedRecordChanged(TypeError):
    """A caller tried to change a record that is shared between callers."""


def _refuse(self: Any, *args: Any, **kwargs: Any) -> Any:
    raise SharedRecordChanged(f"a shared record's {type(self).__name__[6:].lower()} was changed; copy it first")


class FrozenDict(dict):
    """A dictionary that refuses every change. A copy of it (`copy`, `deepcopy`) is an ordinary dictionary."""

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _refuse  # type: ignore[assignment]

    def __copy__(self) -> dict:
        return dict(self)

    def __deepcopy__(self, memo: dict) -> dict:
        return {copy.deepcopy(k, memo): copy.deepcopy(v, memo) for k, v in self.items()}

    def __reduce__(self) -> tuple:
        return (dict, (dict(self),))


class FrozenList(list):
    """A list that refuses every change. A copy of it is an ordinary list."""

    __setitem__ = __delitem__ = __iadd__ = __imul__ = append = extend = insert = pop = remove = clear = _refuse  # type: ignore[assignment]
    sort = reverse = _refuse  # type: ignore[assignment]

    def __copy__(self) -> list:
        return list(self)

    def __deepcopy__(self, memo: dict) -> list:
        return [copy.deepcopy(v, memo) for v in self]

    def __reduce__(self) -> tuple:
        return (list, (list(self),))


def freeze(value: Any) -> Any:
    """The value with every dictionary and list inside it made read-only (new objects; the original is untouched)."""
    if isinstance(value, dict):
        return FrozenDict({k: freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return FrozenList(freeze(v) for v in value)
    return value
