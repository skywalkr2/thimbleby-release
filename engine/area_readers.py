"""Which AI accounts may read an area of life (design 6.32, "Personal life").

There is one way to say who reads what: content levels. A project carries levels, and an account takes some of them (or,
with no list, every level but those made for an area). The picker on an area's page is that same thing seen from the
accounts: ticking an account makes it take the area's own level, unticking an account makes it stop taking it. An area
with no level of its own gets one the first time its accounts change, named from the area and described by its name; an
area everyone may read needs none.

A level made for an area is closed to everyone but the accounts ticked for it: an account added later, or one with no
list, doesn't take it. A level two projects carry says nothing about either alone, so an area that shares its level
gets one of its own before its accounts change, and an account ticked for one is never let into the other. A level an
area inherits from the project above it is never changed here: an account that level keeps out stays out, and the
picker says so.

`plan` works out the changes from the records and the settings as they are and writes nothing. `choose` carries one
choice out: one account, on or off, so two quick presses or two open windows each change only the account they name.
The settings are saved and the choice is recorded as one change (`area.reader`); `take_back` is its Undo, which gives
back only that account's reading.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from engine import areas
from engine import settings as saved_settings
from engine.ai.data_path import UNKNOWN, of_account
from engine.ai.router import AREA_LEVEL, LEVELS, takes
from engine.applier import UndoReport, apply_as_engine, apply_as_person
from engine.state_file import write_whole
from engine.storage import StoreError
from engine.storage.store import id_number

log = logging.getLogger(__name__)

#: What an area's own level is named after: the prefix and the area's name, folded to letters, digits and hyphens.
LEVEL_PREFIX = AREA_LEVEL
OP = "area.reader"
#: The settings a choice may write.
_ALLOW = ("ai.providers.", "ai.content_levels")
#: How often a choice is worked out again when another save of the settings came between.
_TRIES = 5
#: One choice at a time, from reading who reads the area to recording it.
_CHOOSING = threading.RLock()
#: Written once the choices an earlier version saved were looked at (`settle_earlier`).
SETTLED_FILE = "area-readers-settled.json"


@dataclass(frozen=True)
class Choice:
    """One account the picker offers: its short name and the name the person gave it, whether it may read the area now,
    whether reading sends the material away from this computer, and why it can't be ticked (`parent`: a level the
    project above carries keeps it out)."""

    account: str
    name: str
    reads: bool
    leaves: bool
    locked: str | None = None
    #: Where its model runs isn't known: it still counts as leaving; the words say it "may send" it away.
    unknown: bool = False


@dataclass
class Plan:
    """What it takes to carry out the person's choice about one account: the area's own `level` (None when nothing
    changes), the level to add to the AI settings (`new_level`: id and what it covers), the area's content levels after
    the change (`project_levels`, None when they stay), and each account's levels after it (`provider_levels`: a list,
    or None for an account with no list)."""

    level: str | None = None
    new_level: tuple[str, str] | None = None
    project_levels: list[str] | None = None
    provider_levels: dict[str, list[str] | None] = field(default_factory=dict)

    @property
    def changes(self) -> bool:
        return bool(self.new_level or self.project_levels is not None or self.provider_levels)


def candidates(cfg: Any) -> list[str]:
    """The accounts that could read an area's material at all: each one a tier uses that may see internal material,
    once, in tier order."""
    found: list[str] = []
    for tier in cfg.ai.tiers.values():
        for ref in [tier.use, *tier.fallback]:
            name = ref.partition("/")[0] if ref else ""
            provider = cfg.ai.providers.get(name)
            if provider is None or name in found:
                continue
            if LEVELS.index("internal") <= max(LEVELS.index(lvl) for lvl in provider.allowed_data):
                found.append(name)
    return found


def _inherited(view: Any, project_id: str) -> tuple[str, ...]:
    """The levels an area has from the projects above it, not its own."""
    record = view.get("project", project_id)
    parent = record.data.get("parent") if record is not None else None
    return areas.levels_of(view, parent) if parent else ()


def _own(view: Any, project_id: str) -> list[str]:
    record = view.get("project", project_id)
    return list((record.data.get("content_levels") if record is not None else None) or [])


def choices(view: Any, cfg: Any, project_id: str) -> list[Choice]:
    """Each account that could read the area, with whether it does now."""
    levels = frozenset(areas.levels_of(view, project_id))
    inherited = frozenset(_inherited(view, project_id))
    found = []
    for name in candidates(cfg):
        provider = cfg.ai.providers[name]
        found.append(
            Choice(
                account=name,
                name=provider.label or name,
                reads=takes(provider, levels),
                leaves=of_account(provider).leaves,
                unknown=of_account(provider).path == UNKNOWN,
                locked=None if takes(provider, inherited) else "parent",
            )
        )
    return found


def _level_id(cfg: Any, name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "area"
    base, n = f"{LEVEL_PREFIX}{slug}", 1
    found = base
    while found in cfg.ai.content_levels:
        n += 1
        found = f"{base}-{n}"
    return found


def _own_level(view: Any, project_id: str, own: list[str]) -> str | None:
    """The level made for this area that no other project carries, or None."""
    shared = {
        level
        for other in view.list("project")
        if other.id != project_id
        for level in other.data.get("content_levels") or []
    }
    return next((level for level in own if level.startswith(LEVEL_PREFIX) and level not in shared), None)


def _listed(cfg: Any, held: list[str] | None) -> list[str]:
    """What an account takes, written out: one with no list takes every level that wasn't made for an area."""
    return list(held) if held is not None else [lv for lv in cfg.ai.content_levels if not lv.startswith(LEVEL_PREFIX)]


def _others(levels: list[str]) -> set[str]:
    """The levels of a list that weren't made for an area."""
    return {lv for lv in levels if not lv.startswith(LEVEL_PREFIX)}


def _had_no_list(view: Any, account: str, held: list[str]) -> bool:
    """Whether the account named no levels until a choice of who reads an area wrote it the list it has, as the
    settings' own history tells: a list the person wrote, or changed since, is theirs."""
    ours, last = False, None
    for row in view.list("setting_change"):
        if row.data["key"] != f"ai.providers.{account}.content_levels":
            continue
        before, after = row.data.get("before"), row.data.get("after")
        if after is None:
            ours = False
        elif before is None:
            ours = _others(after) != set(after)
        elif before != last or _others(before) != _others(after):
            ours = False
        last = after
    return ours and last == held


def _unlisted(view: Any, account: str, held: list[str], level: str) -> list[str] | None:
    """An account's list without an area's level: none again, once no area's level is left in it, when it had none
    before, so a level defined later is taken as it was then. A list the person wrote stays a list, whatever it says."""
    left = [lv for lv in held if lv != level]
    return None if _others(left) == set(left) and _had_no_list(view, account, held) else left


def plan(view: Any, cfg: Any, project_id: str, account: str, may_read: bool) -> Plan:
    """The changes that make `account` read the area, or stop it, and leave every other account as it is. Raises
    ValueError for an account that isn't one that could read an area, or one a level above the area keeps out."""
    offered = {c.account: c for c in choices(view, cfg, project_id)}
    if account not in offered:
        raise ValueError(f"{account} isn't an account that can read an area")
    if may_read and offered[account].locked:
        raise ValueError(
            f"{offered[account].name} can't read this area: a level the project above it carries keeps it out"
        )
    result = Plan()
    if offered[account].reads == may_read:
        return result
    record = view.get("project", project_id)
    own = _own(view, project_id)
    level = _own_level(view, project_id, own)
    kept = own
    if level is None:
        name = str(record.data.get("name") or project_id)
        level = _level_id(cfg, name)
        result.new_level = (level, name)
        # A level made for an area that another project carries too gives way to this area's own.
        kept = [*(lv for lv in own if not lv.startswith(LEVEL_PREFIX)), level]
    if may_read:
        # What else the area carries and the account doesn't take leaves the area, whose own level now says who reads
        # it; the account taking it would open whatever else carries that level.
        takes_now = _listed(cfg, cfg.ai.providers[account].content_levels)
        kept = [lv for lv in kept if lv == level or lv in takes_now]
    if kept != own:
        result.project_levels = kept
    result.level = level
    for c in offered.values():
        held = cfg.ai.providers[c.account].content_levels
        reads = may_read if c.account == account else c.reads
        if reads and (held is None or level not in held):
            result.provider_levels[c.account] = [*_listed(cfg, held), level]
        elif not reads and held is not None and level in held:
            result.provider_levels[c.account] = _unlisted(view, c.account, held, level)
    return result


def _account_name(cfg: Any, account: str) -> str:
    provider = cfg.ai.providers.get(account)
    return (provider.label if provider is not None else None) or account


def _save(ws: Any, cfg: Any, store: Any, changes: dict[str, Any], env: dict[str, str] | None, read: str) -> Any:
    return saved_settings.save(ws, cfg, store, changes=changes, reset=[], read_fingerprint=read, env=env, allow=_ALLOW)


def choose(
    ws: Any,
    store: Any,
    current: Callable[[], Any],
    project_id: str,
    account: str,
    may_read: bool,
    *,
    env: dict[str, str] | None = None,
) -> str | None:
    """Let `account` read the area, or stop it, from who reads it now: the settings that carry it out and the change
    that records it, together. Returns the change's id, or None when it was so already. Raises ValueError as `plan`
    does, and StoreError when the settings or the change can't be saved, with nothing changed."""
    with _CHOOSING:
        for attempt in range(_TRIES):
            read = saved_settings.fingerprint(ws.config_dir)
            cfg, view = current(), store.read()
            made = plan(view, cfg, project_id, account, may_read)
            if not made.changes:
                return None
            changes: dict[str, Any] = {}
            if made.new_level is not None:
                changes["ai.content_levels"] = {**cfg.ai.content_levels, made.new_level[0]: made.new_level[1]}
            for name, levels in made.provider_levels.items():
                changes[f"ai.providers.{name}.content_levels"] = levels
            try:
                done = _save(ws, cfg, store, changes, env, read)
                break
            except saved_settings.SettingsConflict:
                if attempt == _TRIES - 1:
                    raise
        project = view.get("project", project_id)
        op = {"op": OP, "project": project_id, "account": account, "may_read": may_read}
        op |= {"read_version": project.version}
        if made.project_levels is not None:
            op["content_levels"] = made.project_levels
        who, area = _account_name(cfg, account), project.data.get("name") or project_id
        try:
            return apply_as_person(
                store, cfg, [op], f"Let {who} read {area}" if may_read else f"Stopped {who} reading {area}"
            )
        except StoreError:
            # Not recorded, so not so: the settings go back to what they were.
            before = {c["key"]: c["before"] for c in done.changes}
            _save(ws, cfg, store, before, env, saved_settings.fingerprint(ws.config_dir))
            raise


def is_choice(changeset: Any) -> bool:
    """Whether a change is a choice of who may read an area, whose Undo is `take_back`."""
    return changeset is not None and any(o["op"].get("op") == OP for o in changeset.data["ops"])


def _chosen_again(view: Any, changeset: Any, op: dict[str, Any]) -> bool:
    """Whether a later choice about the same account and area stands: it was made and not taken back."""
    return any(
        other.data["ops"]
        and (id_number(other.id) or 0) > (id_number(changeset.id) or 0)
        and any(
            o["status"] == "applied"
            and o["op"].get("op") == OP
            and (o["op"].get("project"), o["op"].get("account")) == (op["project"], op["account"])
            for o in other.data["ops"]
        )
        for other in view.shared_list("changeset")
    )


def take_back(
    ws: Any,
    store: Any,
    current: Callable[[], Any],
    changeset_id: str,
    indices: Iterable[int] | None = None,
    *,
    env: dict[str, str] | None = None,
) -> UndoReport:
    """Undo a choice: only the account it names reads the area again, or stops, and every choice made since about
    another account holds. Left as it is, with why, when a later choice about that account stands (the latest one is
    taken back first), when it was changed since, or when it can't read the area any more."""
    from engine.dispatcher import undo_changeset

    wanted = None if indices is None else set(indices)
    report = UndoReport()
    with _CHOOSING:
        changeset = store.read().get("changeset", changeset_id)
        for outcome in changeset.data["ops"]:
            op, index = outcome["op"], outcome["index"]
            if outcome["status"] != "applied" or (wanted is not None and index not in wanted):
                continue
            view, cfg = store.read(), current()
            there = view.get("project", op["project"]) is not None
            offered = choices(view, cfg, op["project"]) if there else []
            found = next((c for c in offered if c.account == op["account"]), None)
            if found is None or found.reads != op["may_read"] or _chosen_again(view, changeset, op):
                reason = f"whether {_account_name(cfg, op['account'])} may read it was changed since"
                report.skipped.append({"ops": [index], "reason": reason})
                continue
            if found.locked:
                report.skipped.append({"ops": [index], "reason": "a level the project above it carries keeps it out"})
                continue
            _give_back(ws, store, current, op, env)
            report.restored += undo_changeset(store, changeset_id, [index], settings_back=True).restored
    return report


def _give_back(ws: Any, store: Any, current: Callable[[], Any], op: dict[str, Any], env: dict[str, str] | None) -> None:
    """The settings of one choice as they were for its account. The area keeps the level of its own."""
    for attempt in range(_TRIES):
        read = saved_settings.fingerprint(ws.config_dir)
        cfg = current()
        made = plan(store.read(), cfg, op["project"], op["account"], not op["may_read"])
        if made.new_level is not None or made.project_levels is not None:
            # The area's level is gone or shared since: a choice of its own, with a change of its own.
            choose(ws, store, current, op["project"], op["account"], not op["may_read"], env=env)
            return
        changes = {f"ai.providers.{name}.content_levels": levels for name, levels in made.provider_levels.items()}
        try:
            _save(ws, cfg, store, changes, env, read)
            return
        except saved_settings.SettingsConflict:
            if attempt == _TRIES - 1:
                raise


# ---- choices an earlier version saved ------------------------------------------------------------------------------


def _made_at(rows: list[Any], key: str, there: Callable[[Any], bool]) -> datetime | None:
    """When a setting first came to hold something, as the person's changes tell it, or None."""
    for row in rows:
        if row.data["key"] == key and there(row.data.get("after")) and not there(row.data.get("before")):
            return datetime.fromisoformat(str(row.data["at"]))
    return None


def settle_earlier(ws: Any, store: Any, current: Callable[[], Any], *, env: dict[str, str] | None = None) -> str | None:
    """Once, for a workspace from before a level made for an area was closed to an account with no list. Such an account
    read every area. One that was there when an area's level was made was left ticked then, so it is written into its
    list and goes on reading the area. One added since, or that nothing says was there, was never ticked: it no longer
    reads the area, and What changed says so, with an Undo that ticks it. Returns that change's id, or None."""
    path = ws.private_dir / SETTLED_FILE
    if path.exists():
        return None
    with _CHOOSING:
        read = saved_settings.fingerprint(ws.config_dir)
        cfg, view = current(), store.read()
        rows = sorted(view.list("setting_change"), key=lambda r: str(r.data["at"]))
        ticked: dict[str, list[str]] = {}
        closed: list[tuple[Any, str]] = []
        for project in view.list("project"):
            for level in project.data.get("content_levels") or []:
                if not level.startswith(LEVEL_PREFIX) or level not in cfg.ai.content_levels:
                    continue
                made = _made_at(rows, "ai.content_levels", lambda v, lv=level: lv in (v or {}))
                for name in candidates(cfg):
                    if cfg.ai.providers[name].content_levels is not None:
                        continue
                    added = _made_at(rows, f"ai.providers.{name}", bool)
                    if made is not None and added is not None and added < made:
                        ticked.setdefault(name, []).append(level)
                    elif (project, name) not in closed:
                        closed.append((project, name))
        if ticked:
            changes = {
                f"ai.providers.{name}.content_levels": [*_listed(cfg, None), *dict.fromkeys(levels)]
                for name, levels in ticked.items()
            }
            _save(ws, cfg, store, changes, env, read)
        change = None
        if closed:
            ops = [
                {"op": OP, "project": p.id, "account": name, "may_read": False, "read_version": p.version}
                for p, name in closed
            ]
            said = ", ".join(
                f"{_account_name(cfg, name)} no longer reads {project.data.get('name') or project.id}"
                for project, name in closed
            )
            change = apply_as_engine(store, cfg, ops, f"{said}: you never ticked it there", via="area_readers")
        write_whole(path, json.dumps({"at": datetime.now(UTC).isoformat()}) + "\n")
        return change
