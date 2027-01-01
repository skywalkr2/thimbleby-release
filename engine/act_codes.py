"""The passwords, codes and account numbers an outward act holds, each named for the person's yes (design 6.12).

Whether a stored code goes to someone is decided at the yes, not from the sentence that asked for the draft. Every
text of the act is looked over, at any depth: its parts and what its target calls the entry, with the finder of
`engine/secret_words.py`; and the names a service or a person gave to a place (the account, a recipient's address, a
calendar, a folder, a label), for the values the records hold, however they are written there ("90 417"). A long id a
service made is none by its shape. Each value is one `Code`, with the name it is known by and a key the yes repeats.

The key belongs to the value and not to its name, so a tick given for one value never lets another go under the same
name. It is made from the value with a random key kept in this computer's private folder (`TICK_KEY`), so neither what
is saved with the yes nor what the browser gets can be tried against every short number there is. A yes whose key
can't be made again (the workspace on another computer, an act approved before keys were made this way) asks once more.

A yes counts only when the person ticked each one on that very act, so a yes given to several acts at once and a
standing yes never cover one (`problem`). The publisher looks again when it sends: a value stored since the yes, which
nobody was shown, asks for a new one (`unseen`).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from engine.act_sides import listed
from engine.legacy_names import private_dir
from engine.own_accounts import own_names
from engine.secret_words import Secret, bare, finder
from engine.secrets_kept import JOIN, look, whole
from engine.sides import word
from engine.state_file import changing, write_whole

_log = logging.getLogger(__name__)

#: What a stale act says changed when a code nobody was shown stands in it.
CHANGED = "code"
#: The file of the private folder that holds what a tick's key is made with, and how long that is.
TICK_KEY = "tick-key"
_TICK_KEY_LENGTH = 64
#: A tick's key is written in letters that make no word, so it never happens to hold the digits of a code.
TIE_LETTERS = str.maketrans("0123456789abcdef", "bcdfghjklmnpqrst")
#: What the target holds that is one of a few choices, a time or a record's id, and no text anyone wrote.
_NO_TEXT = frozenset(
    {
        "kind",
        "action",
        "role",
        "person",
        "about",
        "answer",
        "start",
        "end",
        "proposed_start",
        "proposed_end",
        "alarm_minutes",
    }
)
#: The target's own words for a reader; everything else in it is a name of a place or an address.
_WORDS = frozenset({"title"})
#: The parts that name or place something and are no sentence: what a sentence tells by itself isn't looked for there.
_NAMES = frozenset(
    {"id", "source", "group", "sha256", "run", "op", "kind", "start", "end", "due", "at", "day", "date", "until"}
)
_LONGEST_NAME = 60


@dataclass(frozen=True)
class Code:
    """One password, code or account number an act holds: the key the yes names it by, and what it is called."""

    key: str
    name: str


#: The keys made up for a private folder that can't be read or written, until the app stops.
_MADE_UP: dict[str, str] = {}


def _tick_key(store: Any) -> bytes:
    """What the keys of this workspace's ticks are made with: random, made at the first use, readable by this user
    alone, and in no backup or export. Where the file can't be kept, one that lasts until the app stops: a yes then
    asks again after a restart, and nothing goes out on it."""
    path = private_dir(store.path.parent) / TICK_KEY
    with changing(path):
        try:
            kept = path.read_text(encoding="utf-8").strip() if path.exists() else ""
            if len(kept) == _TICK_KEY_LENGTH:
                return kept.encode()
            kept = secrets.token_hex(_TICK_KEY_LENGTH // 2)
            write_whole(path, kept + "\n", mode=0o600)
            return kept.encode()
        except (OSError, UnicodeDecodeError):
            _log.warning("the key for the ticks on passwords and codes can't be kept; one lasts until the app stops")
            return _MADE_UP.setdefault(str(path), secrets.token_hex(_TICK_KEY_LENGTH // 2)).encode()


def _texts(value: Any, path: tuple[Any, ...], *, named: bool) -> Iterator[tuple[tuple[Any, ...], str, bool]]:
    """Every text and number under a value, at any depth, with where it is and whether it is a name and no sentence."""
    if isinstance(value, Mapping):
        for key, inner in value.items():
            yield from _texts(inner, (*path, key), named=named or key in _NAMES)
    elif isinstance(value, (list, tuple)):
        for i, inner in enumerate(value):
            yield from _texts(inner, (*path, i), named=named)
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
        yield path, str(value), named


def _read(data: Mapping[str, Any], mine: Collection[str] = ()) -> Iterator[tuple[tuple[Any, ...], str, bool]]:
    """Every text of an act, in the order it is read: its words first, then the places and addresses it names. `mine` is
    what the person's own accounts and addresses are called: nothing in one is a value, since whoever gets the message
    sees it anyway."""
    target = data.get("target") or {}
    there = {k: v for k, v in target.items() if k not in _NO_TEXT and k != "recipients"}
    yield from _texts({k: v for k, v in there.items() if k in _WORDS}, ("target",), named=False)
    yield from _texts(data.get("parts") or {}, ("parts",), named=False)
    yield from _texts({k: v for k, v in there.items() if k not in _WORDS}, ("target",), named=True)
    for i, r in enumerate(target.get("recipients") or ()):
        kept = {k: v for k, v in r.items() if k not in _NO_TEXT and not (k == "address" and _plain(v) in mine)}
        yield from _texts(kept, ("target", "recipients", i), named=True)
    if _plain(data.get("account")) not in mine:
        yield from _texts(data.get("account"), ("account",), named=True)


def _plain(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _own(store: Any, cfg: Any) -> set[str]:
    """What the person's own accounts and addresses are called, each written plainly."""
    from engine.reply_lines import my_addresses

    return {_plain(n) for n in [*own_names(cfg), *(a.email for a in my_addresses(store.read(), cfg))]}


def _found(store: Any, cfg: Any, data: Mapping[str, Any]) -> list[tuple[Secret, list[Secret]]]:
    """Each value the act's texts hold, in the order they are read, with every name it goes by."""
    seen = look(store, cfg)
    found: dict[str, tuple[Secret, list[Secret]]] = {}
    read = list(_read(data, _own(store, cfg)))
    around = "\n".join(text for _, text, _ in read)  # a password that is a plain word may stand in a part of its own
    for path, text, named in read:
        if named:
            held = whole(seen.find.alone(text, seen.values(), around=around, asked=True))
        else:
            held = seen.over(text, around=around, asked=True)
        for secret in held:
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
    """Every password, code or account number the act's texts hold, each once."""
    found = _found(store, cfg, data)
    if not found:
        return []
    tick_key = _tick_key(store)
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
            name = word(cfg, "act.codes.another").format(name=name, number=count[kind])
        tie = hmac.new(tick_key, bare(secret.value).encode(), hashlib.sha256).hexdigest().translate(TIE_LETTERS)
        out.append(Code(f"code:{tie}", name))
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
