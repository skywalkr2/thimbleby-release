"""How a message's headers are parsed: with the email package's own reader, which takes time with the square of a
value's length, fails on a value whose brackets nest deeply, and reads a header again every time it is asked for. A
message's sender writes those values, so here each is read once and none can hold the read up or end it. What people and
threads need (names, addresses, the subject, Message-IDs) is read from the raw lines instead
(`engine.connectors.mailbox.raw_headers`)."""

from __future__ import annotations

import re
from email.policy import EmailPolicy
from typing import Any

#: The most characters of a value the parser is given. Real ones are far shorter: a file name written in several
#: encoded pieces is the longest.
VALUE_MAX = 4096
#: The most characters of a value once a message's long ones have used up `_LONG_WORK`.
_VALUE_SHORT = 256
#: The most characters of a header that only ever holds one short word.
_WORD_MAX = 64
_ONE_WORD = frozenset({"content-transfer-encoding", "mime-version"})
#: How much parsing one message's long values may ask for, as the sum of their lengths squared: hundreds of attachments
#: with long encoded names, or a dozen values as long as `VALUE_MAX`.
_LONG_WORK = 12 * VALUE_MAX**2
#: The most opening brackets of a value the parser is given.
_BRACKETS_MAX = 50
#: Where a value's comments and parameters begin; what stands before is the value itself.
_BEFORE_DETAILS = re.compile(r"[;(\[]")


class BoundedPolicy(EmailPolicy):
    """The email package's default way of reading a message, with its headers read once each and bounded. Made anew
    for each message."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        object.__setattr__(self, "_read", {})
        object.__setattr__(self, "_work", [0])

    def header_fetch_parse(self, name: str, value: str) -> Any:
        if hasattr(value, "name"):  # already read
            return value
        asked = (name, value)
        if asked not in self._read:
            self._read[asked] = self._parsed(name, value)
        return self._read[asked]

    def _parsed(self, name: str, value: str) -> Any:
        value = value[: _WORD_MAX if name.lower() in _ONE_WORD else VALUE_MAX]
        if len(value) > _VALUE_SHORT:
            self._work[0] += len(value) ** 2
            if self._work[0] > _LONG_WORK:
                value = value[:_VALUE_SHORT]
        if value.count("(") > _BRACKETS_MAX:  # the parser goes one level deeper for each
            value = _BEFORE_DETAILS.split(value, maxsplit=1)[0]
        try:
            return super().header_fetch_parse(name, value)
        except ValueError:  # a parameter numbered past any number the parser reads
            return super().header_fetch_parse(name, _BEFORE_DETAILS.split(value, maxsplit=1)[0])
