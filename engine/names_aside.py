"""The configured names, set aside for the checks that read a language word list.

A system, project, team or person called by a common word ("Ledger", "Confirm") would otherwise trip a check that looks
for that word. Those checks read a copy of the text in which every configured name is replaced; the text kept, and every
other check, read the text as written. A name is matched whole (never inside a longer word) and with its exact capitals,
the longest first, so a lowercase use of the same word is still read.
"""

from __future__ import annotations

import re
from typing import Any

from engine import draft_checks

#: What a set-aside name becomes: one character outside every word, so the copy cannot match a word list through it.
ASIDE = "\ue000"


def terms_of(view: Any) -> list[str]:
    """Names the workspace knows that aren't a person's: glossary terms, projects, organizations and teams."""
    terms = [str(e.data["term"]) for e in view.list("glossary_entry")]
    terms += [str(p.data["name"]) for p in view.list("project")]
    terms += [str(r.data["name"]) for kind in ("organization", "team") for r in view.list(kind)]
    return terms


def configured_names(view: Any) -> list[str]:
    """Every configured name: each person's full name, first name and aliases, then `terms_of`."""
    names = [n for p in view.list("person") for n in draft_checks.person_names(p.data)]
    return [*names, *terms_of(view)]


class NamesAside:
    """The configured names of one check, looked up once and only when a text needs them."""

    def __init__(self, view: Any):
        self._view = view
        self._built = False
        self._pattern: re.Pattern[str] | None = None

    def _compiled(self) -> re.Pattern[str] | None:
        if not self._built:
            names = sorted({n.strip() for n in configured_names(self._view) if n and n.strip()}, key=len, reverse=True)
            if names:
                joined = "|".join(re.escape(n) for n in names)
                self._pattern = re.compile(rf"(?<!\w)(?:{joined})(?!\w)")
            self._built = True
        return self._pattern

    def aside(self, text: str) -> str:
        """`text` with each configured name replaced; a blank text is returned as it is, with no lookup."""
        if not text or not text.strip():
            return text
        pattern = self._compiled()
        return pattern.sub(ASIDE, text) if pattern is not None else text
