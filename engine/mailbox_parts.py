"""A mailbox is one mailbox (design 6.33): a connection that reads another folder of a mailbox the workspace reads (the
mail the person sent, the mail they deleted) is a part of it. It names the mailbox (`mailbox`, its connection's id) and
takes the sides it serves, how private it is, the sign-in and whether it is read from it; removing the mailbox removes
its parts. `part_of` builds one, for every way a mailbox is connected; `follow` runs each time the settings are loaded,
so no save, Undo or hand-edited file leaves a part behind its mailbox.

A connection made before it could name its mailbox is joined to it there when that is certain: the same server and user
(or signed-in account), the person's own sent mail, and made by the app. One that isn't certain is left as it is, but is
never less private than the mailbox it may belong to. Nothing here reads a mailbox or the network."""

from __future__ import annotations

from typing import Any

from engine.config.schema import WatchSource
from engine.data_levels import DATA_LEVELS, data_level_of

#: The core's own kind of mail source; an add-on's signs in through its account instead of these settings.
CORE = "mailbox"
SIGN_IN = ("host", "port", "user", "password")
INBOX = "inbox"


def sign_in_of(connector: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings a mailbox signs in with, as they are set."""
    return {k: settings[k] for k in SIGN_IN if k in settings} if connector == CORE else {}


def with_sign_in(connector: str, settings: dict[str, Any], mailbox: dict[str, Any]) -> dict[str, Any]:
    """A part's settings with its mailbox's sign-in in them."""
    if connector != CORE:
        return dict(settings)
    return {**{k: v for k, v in settings.items() if k not in SIGN_IN}, **sign_in_of(connector, mailbox)}


def part_of(
    mailbox: dict[str, Any], *, source_id: str, label: str, settings: dict[str, Any], role: str, person: str | None
) -> dict[str, Any]:
    """The connection that reads one more folder of a mailbox, as the settings hold it: the mailbox's kind and sign-in
    with the part's own `settings` (its folder), what it is (`role`: sent or deleted), and everything it takes from the
    mailbox. Sent mail is credited to the person, since what is in it is their own."""
    taken = {k: mailbox[k] for k in ("sides", "data_level", "account", "every_minutes") if mailbox.get(k)}
    return {
        "id": source_id,
        "connector": mailbox["connector"],
        "label": label,
        "mailbox": mailbox["id"],
        "role": role,
        # The first read is taken in quietly (one total, one go, one list to look over), not item by item.
        "first_run": "intake",
        "enabled": mailbox.get("enabled", True),
        **taken,
        **({"author": person} if person and role == "sent" else {}),
        "settings": with_sign_in(mailbox["connector"], settings, mailbox["settings"]),
    }


def taken_by(part: dict[str, Any], mailbox: dict[str, Any]) -> dict[str, Any]:
    """What a part takes from its mailbox: its sides, how private it is, its account and its sign-in."""
    return {
        "sides": list(mailbox.get("sides") or []),
        "data_level": mailbox.get("data_level"),
        "account": mailbox.get("account"),
        "settings": with_sign_in(part["connector"], part["settings"], mailbox["settings"]),
    }


def parts(sources: list[Any], mailbox_id: str) -> list[Any]:
    """The connections that are parts of this mailbox, as they are listed (records or plain data)."""
    return [s for s in sources if (s.get("mailbox") if isinstance(s, dict) else s.mailbox) == mailbox_id]


def removed_with(sources: list[dict[str, Any]], source_id: str) -> list[dict[str, Any]]:
    """What goes when a source is removed: the source, and for a mailbox its parts."""
    return [s for s in sources if s["id"] == source_id] + parts(sources, source_id)


def sign_ins_going(going: list[dict[str, Any]]) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    """Whose kept secrets go with these sources: their owners, and the sources as they name them. A part that is
    removed alone leaves its mailbox's sign-in where it is."""
    ids = {s["id"] for s in going}
    alone = [s.get("mailbox") and s["mailbox"] not in ids for s in going]
    named = [
        {**s, "settings": {k: v for k, v in s["settings"].items() if k not in SIGN_IN}} if part else s
        for s, part in zip(going, alone, strict=True)
    ]
    return tuple(f"source:{s['id']}" for s in going), named


def _folder(source: WatchSource) -> str:
    """The folder a mail source reads, by the setting its kind names one with; empty when it names none."""
    from engine.connectors.folder_names import spelled

    if source.connector == CORE:
        return spelled(str(source.settings.get("folder") or INBOX))
    value = next((v for k, v in source.settings.items() if "folder" in k.lower() and v), "")
    return str(value[0] if isinstance(value, list) else value)


def _account(source: WatchSource) -> tuple[str, ...]:
    if source.connector == CORE:
        return tuple(str(source.settings.get(k) or "").casefold() for k in ("host", "user"))
    return (str(source.account or "").casefold(),)


def _reads_sent(source: WatchSource, cfg: Any) -> bool:
    """Whether a source reads sent or deleted mail: the app gave it that role, or it reads a folder of the person's own
    mail besides the inbox (for an add-on's kind, one with a usual name for sent mail)."""
    from engine.sent_folders import is_sent

    if source.role is not None:
        return True
    person = cfg.workspace.user.person
    if not person or source.author != person:
        return False
    folder = _folder(source)
    if source.connector == CORE:
        return folder.casefold() != INBOX
    return "/" in source.connector and bool(folder) and is_sent(folder, cfg)


def _mailboxes(source: WatchSource, cfg: Any) -> list[WatchSource]:
    """The mailboxes a source of sent or deleted mail may belong to: the other sources of its kind and account that are
    no part themselves."""
    if source.connector == CORE and not all(_account(source)):
        return []
    return [
        m
        for m in cfg.watch.sources
        if m.id != source.id
        and m.connector == source.connector
        and m.mailbox is None
        and not _reads_sent(m, cfg)
        and _account(m) == _account(source)
    ]


def _certain(source: WatchSource, cfg: Any) -> WatchSource | None:
    """The one mailbox the app made a source of sent or deleted mail for, or None when that isn't certain. What the app
    made holds its role, or reads a sent folder under the mailbox's name or with the very same sign-in; another folder
    the person added themselves is theirs, whatever its name."""
    from engine.sent_folders import is_sent

    found = _mailboxes(source, cfg)
    folder = _folder(source)
    exact = [m for m in found if m.label and source.label in (f"{m.label} ({f})" for f in _spellings(source, folder))]
    named = exact or [m for m in found if m.label and source.label.startswith(f"{m.label}, ")]
    one = found[0] if len(found) == 1 else named[0] if len(named) == 1 else None
    if one is None:
        return None
    if one in exact or source.role is not None:
        return one
    if not is_sent(folder, cfg):
        return None
    same = source.settings.get("password")
    return one if one in named or (same and same == one.settings.get("password")) else None


def _spellings(source: WatchSource, folder: str) -> set[str]:
    """A folder's name as people read it, and as the settings hold it."""
    return {folder, str(source.settings.get("folder") or folder)}


def least_private(source: WatchSource, cfg: Any) -> str | None:
    """The level a source of sent or deleted mail never goes below: the most private of the mailboxes it may belong to;
    None for any other source."""
    if source.mailbox is not None or not _reads_sent(source, cfg):
        return None
    return max((data_level_of(cfg, m) for m in _mailboxes(source, cfg)), key=DATA_LEVELS.index, default=None)


def follow(cfg: Any) -> None:
    """Join the parts the app made before to their mailboxes, and give every part what it takes from its mailbox, in
    the settings as loaded. A part whose mailbox is gone stands on its own, as it was last saved."""
    sources: list[WatchSource] = cfg.watch.sources
    by_id = {s.id: s for s in sources}
    for s in sources:
        box = by_id.get(s.mailbox or "")
        if s.mailbox is not None and (box is None or box is s or box.connector != s.connector or box.mailbox):
            s.mailbox = None
    loose = [s for s in sources if s.mailbox is None and _reads_sent(s, cfg)]
    for s, box in [(s, _certain(s, cfg)) for s in loose]:
        if box is not None:
            s.mailbox = box.id
    for s in sources:
        if s.mailbox is not None:
            box = by_id[s.mailbox]
            for key, value in taken_by(s.model_dump(), box.model_dump()).items():
                setattr(s, key, value)
            s.enabled = s.enabled and box.enabled
        elif (floor := least_private(s, cfg)) and DATA_LEVELS.index(data_level_of(cfg, s)) < DATA_LEVELS.index(floor):
            s.data_level = floor  # type: ignore[assignment]
