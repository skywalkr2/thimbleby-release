"""The passwords, codes and account numbers an outward act holds, each named for the person's yes (design 6.12).

Whether a stored code goes to someone is decided at the yes, not from the sentence that asked for the draft. Everything
in the act that others read is looked over with the finder of `engine/secret_words.py`: its parts, and what its target
calls the entry, the place and the notes. Each value it holds, or one the records hold however it is written there
("90 417"), is one `Code`, with the name it is known by and a key the yes repeats. Neither ever holds the value, or
anything made from it.

A yes counts only when the person ticked each one on that very act, so a yes given to several acts at once and a
standing yes never cover one (`problem`). The publisher looks again when it sends: a value stored since the yes, which
nobody was shown, asks for a new one (`unseen`).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from engine.act_sides import listed
from engine.secret_words import Secret, bare, finder
from engine.secrets_kept import JOIN, look, texts
from engine.sides import word

#: What a stale act says changed when a code nobody was shown stands in it.
CHANGED = "code"
#: What the target holds that is no words for a reader: who, when, and the service's own ids and names of places.
_NO_WORDS = frozenset(
    {
        "kind",
        "action",
        "recipients",
        "about",
        "calendar",
        "when",
        "folder",
        "folder_name",
        "label",
        "label_name",
        "start",
        "end",
        "proposed_start",
        "proposed_end",
        "answer",
    }
)
_LONGEST_NAME = 60


@dataclass(frozen=True)
class Code:
    """One password, code or account number an act holds: the key the yes names it by, and what it is called."""

    key: str
    name: str


def _found(store: Any, cfg: Any, data: Mapping[str, Any]) -> list[tuple[Secret, list[Secret]]]:
    """Each value the act's outgoing words hold, in the order they are read, with every name it goes by."""
    target = data.get("target") or {}
    if target.get("kind") == "mailbox":
        return []  # it files mail and says nothing to anyone
    seen = look(store, cfg)
    said = {"target": {k: v for k, v in target.items() if k not in _NO_WORDS}, "parts": dict(data.get("parts") or {})}
    found: dict[str, tuple[Secret, list[Secret]]] = {}
    read = list(texts(said, links=True))
    around = "\n".join(text for _, text in read)  # a password that is a plain word may stand in a part of its own
    for path, text in read:
        for secret in seen.over(text, around=around, asked=True):
            if secret.shape == "link" and JOIN & set(path):
                continue  # the link to join a meeting lets in everyone who is asked
            value = bare(secret.value)
            found.setdefault(value, (secret, seen.known.get(value) or []))
    return list(found.values())


def _called(secret: Secret, names: list[Secret], values: Collection[str]) -> str | None:
    """What a value is known by: the fullest of its names, without any word that could be a value itself."""

    def plain(called: str) -> str:
        kept = [w for w in called.split() if not re.search(r"[\d@]", w) and bare(w) not in values]
        return " ".join(kept)[:_LONGEST_NAME].strip()

    said = {name for s in (names or [secret]) if s.label and (name := plain(s.called or s.label))}
    if not said:
        return None
    return min(said, key=lambda name: (-len(name.split()), name.casefold(), name))


def plain_name(cfg: Any, names: list[Secret], values: Collection[str]) -> str:
    """What a value is called in a list of them, beginning with a capital letter: "Wifi password", "Card number"."""
    if (called := _called(names[0], names, values)) is None:
        called = word(cfg, f"secrets.shape.{next((s.shape for s in names if s.shape), None) or 'key'}")
    return called[:1].upper() + called[1:]


def given(cfg: Any, names: list[Secret], values: Collection[str]) -> str | None:
    """What the person called a value when they said it is one, with the words that go before it: the last name they
    gave it, and that it is an old one when it is. None when they gave it none."""
    marked = [s for s in names if s.marked]
    if not marked:
        return None
    last = next((s for s in reversed(marked) if not s.past), marked[-1])
    find, words = finder(cfg), last.called.split()
    if len(words) > 1 and find.leads(words[0]):
        words = words[1:]
    name = " ".join(w for w in words if bare(w) not in values)
    if not name:
        return None
    said = word(cfg, "act.codes.named" if find.names_a_secret(name) else "act.codes.for").format(name=name)
    return word(cfg, "act.codes.earlier").format(name=said) if last.past else said


def codes(store: Any, cfg: Any, data: Mapping[str, Any]) -> list[Code]:
    """Every password, code or account number the act's outgoing words hold, each once."""
    found = _found(store, cfg, data)
    values = {bare(secret.value) for secret, _ in found}
    out: list[Code] = []
    count: dict[str, int] = {}
    for secret, names in found:
        called = _called(secret, names, values)
        if (own := given(cfg, names, values)) is not None:
            kind, name = own.casefold().removeprefix(word(cfg, "act.codes.named").format(name="").casefold()), own
        elif called is None:
            shape = next((s.shape for s in (secret, *names) if s.shape), None) or "key"
            kind, name = shape, word(cfg, f"act.codes.{shape}")
        else:
            first, _, rest = called.partition(" ")
            whose = first[:1].isupper() and first.endswith(("'s", "’s"))
            if not whose and first[1:] == first[1:].lower():
                called = f"{first.lower()} {rest}".strip()
            kind, name = called.casefold(), called if whose else word(cfg, "act.codes.named").format(name=called)
        count[kind] = count.get(kind, 0) + 1
        if count[kind] > 1:  # two of one name are two lines
            kind, name = (
                f"{kind} {count[kind]}",
                word(cfg, "act.codes.another").format(name=name, number=count[kind]),
            )
        out.append(Code(f"code:{kind}", name))
    return out


def problem(cfg: Any, found: list[Code], ticked: Collection[str], *, several: bool, standing: bool) -> str | None:
    """Why a yes can't be given to an act that holds these: each needs the person's tick on that very act."""
    missing = [c.name for c in found if c.key not in ticked]
    if standing:
        key, names = "act.codes.standing", [c.name for c in found]
    elif several:
        key, names = "act.codes.several", [c.name for c in found]
    else:
        key, names = "act.codes.tick", missing
    return word(cfg, key).format(codes=listed(names)) if names else None


def unseen(store: Any, cfg: Any, data: Mapping[str, Any]) -> list[Code]:
    """The ones an approved act holds that its yes didn't tick: stored since, or found by a better look."""
    ticked = set((data.get("approved") or {}).get("acknowledged") or ())
    return [c for c in codes(store, cfg, data) if c.key not in ticked]
