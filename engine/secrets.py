"""Secret references: config holds `env:NAME` or `file:/path`, never the secret itself."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from engine.legacy_names import OLD_PRIVATE_DIR, PRIVATE_DIR


class SecretHint(str):
    """The input hint of a field that takes a secret reference. It is the one text that names the `env:NAME` and
    `file:/path` forms on screen, because the field can't be filled in without them; the wording check exempts it."""


class SecretError(Exception):
    """A secret reference can't be resolved. The message is plain words for the screen: it names the secret the person
    gave (its name or its file), never a value and never the reference's syntax."""


def resolve_secret(ref: str | None, env: Mapping[str, str] | None = None) -> str | None:
    if ref is None:
        return None
    env = os.environ if env is None else env
    scheme, _, name = ref.partition(":")
    if scheme == "env":
        value = env.get(name)
        if not value:
            raise SecretError(f"a secret isn't set (its name: {name})")
        return value
    if scheme == "file":
        path = Path(name).expanduser()
        if not path.is_file():
            raise SecretError(f"the file that holds a secret isn't there ({path})")
        return path.read_text(encoding="utf-8").strip()
    if scheme == "keychain":
        raise SecretError("keeping a secret in the computer's keychain isn't supported yet")
    raise SecretError("that isn't a way of keeping a secret the app knows; use the form the field's hint shows")


def describe_secret(ref: str | None) -> str:
    """Where a secret reference reads from, in plain words, never the secret itself."""
    if ref is None:
        return "no key is set for this account"
    scheme, _, name = ref.partition(":")
    if scheme == "env":
        return f"key from the secret named {name}"
    if scheme == "file":
        return f"key from the file {Path(name).expanduser()}"
    return "key from another place"


def own_kept(ref: str, private_dir: Path) -> str:
    """A reference to a key the app kept, read from this workspace's own folder. A reference holds the whole path the
    key had when it was kept, so after the workspace was renamed, moved or copied the path names a folder that is gone
    or another copy's: where it names an app's own keys folder elsewhere and this workspace keeps a key of that name, it
    is this workspace's. Any other reference is returned as it is."""
    scheme, _, name = ref.partition(":")
    if scheme != "file" or not name:
        return ref
    there, here = Path(name).expanduser(), Path(private_dir) / "keys"
    if there.parent.name != here.name or there.parent.parent.name not in (PRIVATE_DIR, OLD_PRIVATE_DIR):
        return ref
    own = here / there.name
    try:
        if there.parent.resolve() == here.resolve() or not own.is_file():
            return ref
        return f"file:{own.resolve()}"
    except OSError:
        return ref


def with_own_kept(value: Any, private_dir: Path) -> Any:
    """A setting's value with every kept key it names read from this workspace's own folder (`own_kept`)."""
    if isinstance(value, str):
        return own_kept(value, private_dir) if value.startswith("file:") else value
    if isinstance(value, dict):
        return {k: with_own_kept(v, private_dir) for k, v in value.items()}
    if isinstance(value, list):
        return [with_own_kept(v, private_dir) for v in value]
    return value


_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PATH_START = re.compile(r"(?:[/~\\]|[A-Za-z]:[\\/])")
_MAX_REFERENCE = 1024


class NotAPlace(ValueError):
    """Text typed where only a place a secret is kept is taken, refused. `unset` says it has the shape of a variable's
    name and nothing is set under it (most likely a key shaped like a name); otherwise it isn't a place at all. The
    exception never carries the typed text, which may be the key itself."""

    def __init__(self, *, unset: bool = False) -> None:
        super().__init__("no secret of that name is set" if unset else "not a place a secret is kept")
        self.unset = unset


def checked_reference(typed: str, env: Mapping[str, str] | None = None) -> str:
    """Where a secret is kept, as the person typed it, in the form a setting holds: `env:` and the name of a variable
    that is set in the app's environment, `file:` and a path, or a bare name (the name of an environment variable).
    Anything else is refused with `NotAPlace`, never saved: text that isn't a place is more likely the secret itself,
    and a name nothing is set under is most likely a key shaped like a name. The one check of a typed place, for every
    route and setting."""
    env = os.environ if env is None else env
    text = typed.strip()
    if not text or len(text) > _MAX_REFERENCE or "\n" in text or "\r" in text:
        raise NotAPlace()
    scheme, colon, rest = text.partition(":")
    if not colon:
        scheme, rest = "env", text
    if scheme == "env":
        if not _VARIABLE.match(rest):
            raise NotAPlace()
        if not env.get(rest):
            raise NotAPlace(unset=True)
        return f"env:{rest}"
    if scheme == "file" and _PATH_START.match(rest):
        return text
    raise NotAPlace()
