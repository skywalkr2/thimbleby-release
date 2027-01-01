"""The first-run setup (design 7.8): a short list of steps, each skippable and repeatable, plus the steps plugins add.

A step is done when the workspace shows it (a name and the person's own name, an AI account that passed its test, mail
or a calendar being read, a backup folder, a few people, a first note); skipping is remembered on this computer, in the
workspace's private folder. The new-start walkthrough is a view of these steps: each belongs to one of its screens
(`group`), the ones that count toward finishing are marked, and the screen the person is on is kept beside the skips so
it resumes where they left it, also after a restart.
Also here: checking a folder for backups, listing folders to pick one on this computer, and adding an AI account, whose
pasted key is kept in the private folder and referred to from `ai.yaml`, never written there.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from engine import cloud_folders, folder_rules
from engine.ai.presets import clean_presets, match_family
from engine.ai.program_age import cleaned_tested
from engine.ai.task import CERTIFICATE_ADVICE, CERTIFICATE_PLAIN, UNSUPPORTED_ADVICE, UNSUPPORTED_PLAIN
from engine.connectors import CORE, declared_reads, reads
from engine.legacy_names import private_dir
from engine.shipped import shipped
from engine.state_file import write_whole
from engine.storage import StoreError
from engine.yaml_load import load_yaml

if TYPE_CHECKING:
    from engine.config.schema import CloudFolder

STATE_FILE = "setup.json"
CORE_STEPS = ("workspace", "work", "ai", "mail", "backup", "people", "template", "first_note", "addons")
#: The walkthrough's screens, in order. "welcome" opens a new start and is not a step: nothing about it is counted.
#: "reading" is the wait after Mail and calendar, while Reginald makes its first reading; it is no step either.
#: "work" asks whether the person's work is part of this (Just me, or Me and my work). The first look at the mail is no
#: screen: it is Today's Start line, with its cost. The last screen lists what was set up and what was skipped, and what
#: is optional. A screen id kept from an earlier version that is no longer listed is read as no screen kept.
WALKTHROUGH_STEPS = ("welcome", "you", "work", "ai", "mail", "reading", "people", "backup", "done")
#: The walkthrough screen a core step belongs to; a core step not listed is an optional extra, on the last screen.
CORE_GROUPS = {
    "workspace": "you",
    "work": "work",
    "ai": "ai",
    "mail": "mail",
    "backup": "backup",
    "people": "people",
}
#: The core steps that count, in the order the person meets them: the one list the walkthrough, its last screen and
#: Today's setup line all show. Each is done only when its own thing happened and skipped when the person passed it.
COUNTED_STEPS = frozenset({"workspace", "work", "ai", "mail", "backup", "people"})
#: Why People reads as skipped when the person moved on from it without adding anyone: not everyone has people to add.
NONE_ADDED = "none_added"
#: What the person answered to the work question.
WORK_CHOICES = ("me", "work")
CATALOG = shipped("catalog") / "ai-endpoints.yaml"


@dataclass
class Step:
    id: str  # a core step's id, or a plugin's "<plugin>/<name>"
    done: bool
    skipped: bool
    label: str = ""  # a plugin step's own wording; core steps take theirs from the wording sheet
    explanation: str = ""
    action: str | None = None  # a plugin step's person action, if it has one
    plugin: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)  # core settings a plugin step suggests
    adds: dict[str, list[Any]] = field(
        default_factory=dict
    )  # values a step suggests adding to list settings, not yet on
    kind: str | None = None  # a step the core adds for a plugin: file_types or tiers (the plugin is in `plugin`)
    sign_in: str | None = None  # a step the core adds per sign-in: the sign-in's name
    group: str = "done"  # the walkthrough screen it belongs to (one of WALKTHROUGH_STEPS)
    counted: bool = False  # whether it counts toward finishing the walkthrough
    applies: bool = True  # whether there is anything for the person to do here; a step that doesn't apply isn't offered
    reason: str | None = None  # why a skipped step was skipped, when it needed another step that was skipped


@dataclass
class FolderCheck:
    path: str
    ok: bool
    problem: str | None = None
    free_mb: float | None = None
    #: On the same disk as the workspace and in no cloud drive's folder: a copy there is lost with the disk.
    same_disk: bool = False


@dataclass
class FolderList:
    path: str
    parent: str | None
    folders: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    home: bool = False  # the folder is the person's home folder, which the screen names in words
    trail: list[tuple[str, str, bool]] = field(default_factory=list)  # (name, path, is home): the way down to here
    top: bool = False  # the level above every way down: the home folder and the other drives, in `places`
    places: list[tuple[str, str, bool]] = field(default_factory=list)  # (name, path, is home), on the top level only


# ---- steps -----------------------------------------------------------------------------------------------------------


def _state(ws: Any) -> dict[str, Any]:
    # Read under the lock the writers hold, so a read never lands while the file is being replaced (where a reader would
    # find nothing and read "nothing skipped").
    try:
        with _STATE_LOCK:
            data = json.loads((ws.private_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"skipped": []}
    return data if isinstance(data, dict) else {"skipped": []}


def _save_state(ws: Any, data: dict[str, Any]) -> None:
    """Write the whole file in one step, so a read never finds it half written."""
    write_whole(ws.private_dir / STATE_FILE, json.dumps(data, indent=2) + "\n")


#: Held while the state is read, changed and written, so changes made at the same moment (a screen sends several when it
#: opens) are applied one after the other and none is lost.
_STATE_LOCK = threading.RLock()


@contextmanager
def _changing(ws: Any) -> Iterator[dict[str, Any]]:
    """The state for one change: the block edits it, and it is written when the block ends without an error."""
    with _STATE_LOCK:
        state = _state(ws)
        yield state
        _save_state(ws, state)


def mail_plugins(store: Any) -> set[str]:
    """The running add-ons that provide a source of mail or of a calendar."""
    return {
        name
        for name, manifest in store.plugins.manifests.items()
        if any(reads(connector, manifest.provides.connector_reads) for connector in manifest.provides.connectors)
    }


def read_sources(ws: Any, cfg: Any, store: Any, said: Any) -> list[Any]:
    """The enabled mail and calendar sources that can be read: those whose account is neither signed out nor expired.
    Such a source isn't read until the person signs in again, so it counts for neither the Mail step's done state nor
    the first reading's wait."""
    from engine.sign_in_sources import account_state

    return [
        s
        for s in cfg.watch.sources
        if s.enabled and reads(s.connector, said) and account_state(ws, store, s) not in ("signed_out", "expired")
    ]


def steps(ws: Any, cfg: Any, store: Any) -> list[Step]:
    """Every setup step with whether it is done or skipped: the core's, then each running plugin's. An add-on's own
    steps and sign-ins belong to the mail and calendar screen when it provides a source of mail or of a calendar."""
    from engine.ai.smoke import ai_state
    from engine.backup import state as backup_state
    from engine.sign_in import status

    state = _state(ws)
    skipped = set(state.get("skipped", []))
    view = store.read()
    mail_addons = mail_plugins(store)
    sign_ins = store.plugins.sign_ins()
    signed = {
        name: status(private_dir(ws.root) / "keys" / sign_in.plugin, sign_in) == "signed_in"
        for name, sign_in in sign_ins.items()
    }
    mail_signed = any(signed[name] for name, sign_in in sign_ins.items() if sign_in.plugin in mail_addons)
    said = declared_reads({**CORE, **store.plugins.connectors()})
    mail_read = bool(read_sources(ws, cfg, store, said))
    done = {
        "workspace": _pm_named(cfg, view),  # the workspace's own name is optional; naming yourself is what counts
        "work": work_choice(ws, cfg, view) is not None,
        "template": bool(state.get("template")) or _template_in_use(ws, cfg),
        # The status's one answer: an account in use is set up, tested or not yet (a stale test is the status's own
        # "needs a check"), so no screen calls a working account skipped.
        "ai": ai_state(ws, cfg, store)[0] in ("ok", "untested"),
        "mail": mail_signed or mail_read,
        "backup": backup_state(ws, cfg).last_success is not None,  # a backup was made, not only a folder chosen
        "people": view.count("person", {}) >= 2,
        "first_note": _handed_in(view),
        # Done only once the person chose about the add-ons they installed: with nothing installed it isn't offered.
        "addons": bool(state.get("addons_decided")) and not set(addons_off(ws, cfg)) - set(state["addons_decided"]),
    }
    # People is left out only by the confirmed skip (no screen reached passes it), and says why: nobody was added.
    reasons = {"people": NONE_ADDED}
    found = [
        Step(
            step,
            done[step],
            step in skipped and not done[step],
            group=CORE_GROUPS.get(step, "done"),
            counted=step in COUNTED_STEPS,
            applies=_applies(step, done, ws, cfg, view),
            reason=None if done[step] else reasons.get(step),
        )
        for step in CORE_STEPS
    ]
    for plugin, step in store.plugins.setup_steps():
        finished = store.plugins.setup_step_done(plugin, step)
        found.append(
            Step(
                step.name,
                finished,
                step.name in skipped and not finished,
                label=step.label,
                explanation=step.explanation,
                action=step.action,
                plugin=plugin,
                settings=dict(step.settings),
                adds=_not_yet_on(cfg, step.adds),
                group="mail" if plugin in mail_addons else "done",
            )
        )
    found.extend(_plugin_steps(cfg, store, skipped, mail_addons))
    for name, sign_in in sign_ins.items():
        found.append(
            Step(
                name,
                signed[name],
                name in skipped and not signed[name],
                label=sign_in.label,
                explanation="; ".join(sign_in.allows),
                plugin=sign_in.plugin,
                sign_in=name,
                group="mail" if sign_in.plugin in mail_addons else "done",
            )
        )
    return found


def _handed_in(view: Any) -> bool:
    """Whether the person handed something in themselves (a pasted message or a typed note). A change they made on a
    screen leaves a request of theirs too, with no material and a change no run made; a note on one record is about that
    record, not a first note. So a hand-in is their own request that holds material, or one a run read, or one still
    waiting to be read."""
    for r in view.find("request", {"origin": "pm", "task": "notes"}):
        data = r.data
        # A question typed to the assistant (Ask) and a kind of work started on a record are not a note handed in.
        if data.get("origin") != "pm" or data.get("about") or data.get("task") != "notes":
            continue
        if data.get("source"):
            return True
        changeset = view.get("changeset", data["changeset"]) if data.get("changeset") else None
        if changeset is not None:
            if changeset.data.get("run"):
                return True
        elif data.get("state") != "done" and data.get("note"):
            return True
    return False


def first_go_waiting(store: Any) -> int:
    """How many runs wait for the person's first go right now: what Today's first-go line (Start the assistant) holds.
    Zero once it was pressed, or while nothing has been read yet."""
    from engine.dispatcher import waits_on_first_go

    # Only the requests held for the person are read (through the state's index), not every unfinished one.
    return sum(
        1
        for r in store.read().find("request", {"state": "needs_you"})
        if not r.data.get("dismissed") and waits_on_first_go(r.data)
    )


#: The fields of a request of the person's own that say whether it is a note they handed in (`_handed_in`), and the one
#: that says work is held until the app restarts (`reading`). Its state counts only while no change came of it.
_NOTE_FIELDS = {"origin", "task", "about", "source", "note", "changeset", "waiting"}


def touched_families(store: Any, after: int, kinds: list[str]) -> list[str]:
    """The screen families the writes after ledger position `after` touch beyond what their kinds name.

    The setup: when a request held for the person's go was written (`first_go_waiting`), when what makes a request a
    note they handed in changed (`_handed_in`), or when the change a run made for one was made or removed. Undoing or
    applying a change leaves both as they were.

    The sides, whose records are counted: when a to-do or a request was made, removed or restored, or a project's id
    came into it or left it. A to-do's date or a request's state moves no record between sides."""
    if not {"action", "changeset", "request"} & set(kinds):
        return []
    view = store.read()
    written = view.changed_fields(after, ("action", "changeset", "request"))
    found = set()
    gone = {(kind, record_id) for kind, record_id, name, _, _ in written if name is None}
    if any(kind == "request" for kind, _ in gone):
        found.add("setup")
    fields: dict[str, set[str | None]] = {}
    behind = set()
    for kind, record_id, name, _, _ in written:
        if kind == "request":
            fields.setdefault(record_id, set()).add(name)
        elif kind == "changeset" and name in (None, "run", "request"):
            behind.add(record_id)
    made_by_a_run = {
        str(c.data["request"])
        for c in view.get_many("changeset", behind).values()
        if c.data.get("request") and c.data.get("run")
    }
    for request in view.get_many("request", {*fields, *made_by_a_run}).values():
        data, changed = request.data, fields.get(request.id, set())
        if data.get("approval") and changed:
            found.add("setup")
        if data.get("origin") != "pm" or data.get("task") != "notes" or data.get("about"):
            continue
        if request.id in made_by_a_run or changed & _NOTE_FIELDS or ("state" in changed and not data.get("changeset")):
            found.add("setup")
    if any(kind != "changeset" for kind, _ in gone):
        found.add("business")
    projects = [json.dumps(project.id) for project in view.list("project")]
    if any(
        project in value
        for kind, *_, before, now in written
        if kind != "changeset"
        for value in (before, now)
        for project in projects
    ):
        found.add("business")
    return sorted(found)


def _applies(step: str, done: dict[str, bool], ws: Any, cfg: Any, view: Any) -> bool:
    """Whether there is anything for the person to do at an optional step. The add-ons step is for connecting mail and a
    calendar, so it goes once mail is connected and is offered only while an installed add-on is off; the starting
    templates are for a workspace that was given no jobs in setup."""
    if step == "addons":
        return not done["mail"] and bool(addons_off(ws, cfg))
    if step == "template":
        return not _jobs_given(view, cfg)
    return True


def _jobs_given(view: Any, cfg: Any) -> bool:
    """Whether anything was listed under a side (what a business works on): a project inside one of the sides."""
    from engine import sides

    held = {s.project for s in sides.side_list(view, cfg)}
    return any(p.data.get("parent") in held for p in view.list("project"))


def _walkthrough_state(state: dict[str, Any]) -> dict[str, Any]:
    mine = state.get("walkthrough")
    return mine if isinstance(mine, dict) else {}


def _not_yet_on(cfg: Any, adds: dict[str, tuple[Any, ...]]) -> dict[str, list[Any]]:
    """For each list setting a step adds to, the values the person's list lacks now; a list that has them all is left
    out."""
    found = {}
    for key, values in adds.items():
        have = cfg.value(key)
        have = have if isinstance(have, list) else []
        missing = [v for v in values if v not in have]
        if missing:
            found[key] = missing
    return found


#: The list setting of the media types files may have.
ACCEPTED_TYPES = "storage.files.accepted_types"


def _plugin_steps(cfg: Any, store: Any, skipped: set[str], mail_addons: set[str]) -> list[Step]:
    """The steps the core adds for running add-ons from what they declare: one to add the media types their file kinds
    take to the accepted ones (done when all are on the list), and one to map each add-on's own tiers to accounts (done
    once every tier of it that a kind of its work names is mapped). A step with nothing left to do isn't offered."""
    from engine import pack_tiers

    found = []
    for plugin, types in sorted(store.plugins.declared_media_types().items()):
        missing = _not_yet_on(cfg, {ACCEPTED_TYPES: tuple(types)})
        step_id = f"{plugin}/file-types"
        found.append(
            Step(
                step_id,
                not missing,
                step_id in skipped and bool(missing),
                plugin=plugin,
                adds=missing,
                kind="file_types",
                group="mail" if plugin in mail_addons else "done",
                applies=bool(missing),
            )
        )
    tiers = pack_tiers.declared(cfg, store.plugins)
    for plugin in sorted({t.plugin for t in tiers}):
        mine = [t for t in tiers if t.plugin == plugin and t.used_by]
        if not mine:
            continue
        finished = all(t.mapped for t in mine)
        step_id = f"{plugin}/tiers"
        found.append(
            Step(
                step_id,
                finished,
                step_id in skipped and not finished,
                plugin=plugin,
                kind="tiers",
                group="mail" if plugin in mail_addons else "done",
                applies=not finished,
            )
        )
    return found


def work_choice(ws: Any, cfg: Any, view: Any) -> str | None:
    """What the person said about their work: "work" when a work side exists (or they chose it), "me" when they chose
    Just me, none while the question is unanswered."""
    from engine import sides

    if sides.business_project(view, cfg) is not None:
        return "work"
    chosen = _state(ws).get("work")
    return chosen if chosen in WORK_CHOICES else None


def note_set_by_setup(ws: Any, values: dict[str, Any]) -> None:
    """Keep the settings a setup step just wrote, with the values it wrote, so Settings reads them as set up and not as
    changed by the person. A later change by the person to another value reads as theirs."""
    if not values:
        return
    with _changing(ws) as state:
        mine = dict(state["set_by_setup"]) if isinstance(state.get("set_by_setup"), dict) else {}
        state["set_by_setup"] = {**mine, **values}


def forget_set_by_setup(ws: Any, keys: list[str]) -> None:
    """The person saved these settings themselves, so they no longer read as set up."""
    held = _state(ws).get("set_by_setup")
    if not isinstance(held, dict) or not any(k in held for k in keys):
        return
    with _changing(ws) as state:
        mine = dict(state["set_by_setup"]) if isinstance(state.get("set_by_setup"), dict) else {}
        state["set_by_setup"] = {k: v for k, v in mine.items() if k not in keys}


def set_by_setup(ws: Any) -> dict[str, Any]:
    """The settings a setup step wrote and the values it wrote, as kept on this computer."""
    held = _state(ws).get("set_by_setup")
    return dict(held) if isinstance(held, dict) else {}


def keep_work_choice(ws: Any, choice: str) -> None:
    """Keep the answer to the work question on this computer, beside the skips."""
    if choice not in WORK_CHOICES:
        raise StoreError(f"there is no work choice {choice}")
    with _changing(ws) as state:
        state["work"] = choice


def clear_work_choice(ws: Any) -> None:
    """Forget the answer to the work question, so it reads as unanswered again (the last side was taken back out)."""
    with _changing(ws) as state:
        state.pop("work", None)


def first_go_given(ws: Any, cfg: Any) -> bool:
    """Whether the first go was given (the AI step's "turn Reginald on", or the first go anywhere else), or the
    workspace asks for none (`ai.budgets.first_go` off). Until then all of the assistant's work is held."""
    return not cfg.ai.budgets.first_go or bool(_state(ws).get("first_go_given"))


def first_go_holds(ws: Any, cfg: Any) -> bool:
    """Whether the assistant's work waits for the first go: the workspace asks for one and it wasn't given. Nothing
    else ends the wait: not a saved or checked account, a price of nothing, or one item the person started alone."""
    return not first_go_given(ws, cfg)


def keep_earlier_go(ws: Any, store: Any, cfg: Any) -> bool:
    """A workspace the assistant already worked in, from before the go was kept, counts as having given it: true when
    a run that answered was made for a request the person hadn't started alone. Looked at once, when the app starts."""
    if first_go_given(ws, cfg):
        return False
    view = store.read()
    asked = {r.data.get("request") for r in view.find("run", {"outcome": "ok"})} - {None}
    if not any((req := view.get("request", i)) is not None and req.data.get("approval") != "granted" for i in asked):
        return False
    give_first_go(ws)
    return True


def give_first_go(ws: Any) -> None:
    """Keep that the person gave the first go, on this computer, beside the skips."""
    with _changing(ws) as state:
        state["first_go_given"] = True


@dataclass
class Reading:
    """Reginald's first reading after Mail and calendar, for the screen that waits for it. `state` is none (nothing to
    wait for: `why` says mail was left out or there is no AI account), working (`stage` says what it is doing) or
    done. `sources` is how many mail and calendar sources are read and `read` how many were read once;
    `restart_waits` is how many of its requests are held until the person restarts the app."""

    state: str
    why: str | None = None
    stage: str | None = None
    sources: int = 0
    read: int = 0
    found: int = 0
    waiting: int = 0
    until: str | None = None
    pending: list[str] = field(default_factory=list)
    restart_waits: int = 0
    #: Which spending limit holds the sorting (`day` or `month`), and when it lifts, while one does.
    limit: str | None = None
    limit_until: str | None = None
    #: Where all the reading stands, older mail included, as a dict; the step never waits for it.
    standing: dict | None = None


def reading(ws: Any, cfg: Any, store: Any, found: list[Step], now: Any = None) -> Reading:
    """Where Reginald's first reading stands. Nothing to wait for when mail was left out (or none is read) or there
    is no AI account. Otherwise it is working while a source hasn't been read, while the mail it took in is being
    sorted, and while the look at who the person writes to is queued or running; a go the person must give is waited
    for on the screen that shows it, never here."""
    from datetime import UTC, datetime

    from engine import person_look
    from engine.ai import measure
    from engine.dispatcher import person_is_set

    by = {s.id: s for s in found}
    if not (by.get("mail") and by["mail"].done):
        return Reading("none", why="no_mail")
    if not (by.get("ai") and by["ai"].done):
        return Reading("none", why="no_ai")
    said = declared_reads({**CORE, **store.plugins.connectors()})
    sources = read_sources(ws, cfg, store, said)
    if not sources:
        return Reading("none", why="no_mail")
    view = store.read()
    moment = now or datetime.now(UTC)
    still, waiting = person_look.first_read_standing(view, sources, moment)
    # What was really taken in: the items handed in from the sources, whichever read took them (the first read, a full
    # read that stopped partway, or a later one), never a count a read only meant to take.
    ids = {s.id for s in sources}
    from engine import acquisition

    # The messages taken in from the sources, by whichever read took them (the first window, a full read that stopped
    # partway), from the one acquisition snapshot the header reads too.
    snap = acquisition.snapshot(store, cfg, moment)
    shown = [p for p in snap.sources if p.source in ids]
    taken = sum(p.first_window.found + p.history.found for p in shown)
    base: dict[str, Any] = {
        "sources": len(sources),
        "read": len(sources) - len(still) - len(waiting),
        "found": taken,
        "standing": asdict(snap.standing),
        "waiting": len(waiting),
        "until": min((u for _, u in waiting), default=None),
        # What is still being read, by name, while the list is short enough to say.
        "pending": [s.label or s.id for s in still] if len(still) <= cfg.ui.walkthrough.reading_names else [],
    }
    if base["until"] is not None:
        base["until"] = base["until"].isoformat()
    # Work held until the person restarts the app never moves by itself: the step says so, as Today does.
    from engine.worker import held_for_restart

    base["restart_waits"] = sum(
        1
        for r in view.list("request")
        if r.data.get("state") == "queued" and not r.data.get("dismissed") and held_for_restart(r.data.get("waiting"))
    )
    if still:
        return Reading("working", stage="fetching", **base)
    sorting_requests = [
        r
        for r in view.list("request")
        if r.data["state"] in ("queued", "running")
        and not r.data.get("dismissed")
        # The read of older mail carries on in the background: only each source's first window is waited for.
        and not r.data.get("intake_older")
        and (r.data.get("intake") in ids or (r.data["task"] == "notes" and r.data.get("origin") == "input"))
    ]
    if sorting_requests:
        held = measure.held_by_limit(store, cfg, sorting_requests, moment)
        if held is not None:
            return Reading("working", stage="limit", limit=held[0], limit_until=held[1].isoformat(), **base)
        return Reading("working", stage="sorting", **base)
    looking = any(
        r.data["task"] == person_look.TASK and r.data["state"] in ("queued", "running") for r in view.list("request")
    )
    if looking or (person_is_set(store, cfg) and person_look.due(store, cfg, moment, ws)):
        return Reading("working", stage="looking", **base)
    if waiting:
        # A source the service asked to wait on is waiting, with its time: the person goes on, and the read carries on.
        return Reading("working", stage="waiting", **base)
    return Reading("done", **base)


def people_by_hand(found: list[Step]) -> bool:
    """Whether the People step offers adding by hand only: with mail left out (or none connected), or no AI account,
    Reginald has no one to suggest."""
    by = {s.id: s for s in found}
    return not (by.get("mail") and by["mail"].done and by.get("ai") and by["ai"].done)


#: The name under which the confirmed "I'll say later" of the Mail step's account question is kept beside the skips.
SIDES_LATER = "mail_sides"


def sides_later(ws: Any) -> bool:
    """Whether the person confirmed leaving the accounts not assigned (the Mail step's "I'll say later"), so the step
    goes on without the account question until something changes."""
    return SIDES_LATER in _state(ws).get("skipped", [])


def walkthrough_ended(ws: Any) -> bool:
    """Whether the person pressed the walkthrough's last button."""
    return bool(_walkthrough_state(_state(ws)).get("finished"))


def walkthrough_may_open(ws: Any, cfg: Any) -> bool:
    """Whether the walkthrough may still open by itself, told from the small file alone, without reading the steps:
    never on the sandbox workspaces, and never once the person closed or finished it. Every step being done also keeps
    it shut, which only `walkthrough` can tell."""
    mine = _walkthrough_state(_state(ws))
    return not cfg.workspace.demo and not (mine.get("closed") or mine.get("finished"))


def finished(found: list[Step]) -> bool:
    """Every step that counts toward finishing is done or skipped. The optional extras never count."""
    return all(s.done or s.skipped for s in found if s.counted)


# ---- the walkthrough -------------------------------------------------------------------------------------------------


@dataclass
class Walkthrough:
    open: bool  # it should open by itself now
    step: str  # the screen to open at (one of WALKTHROUGH_STEPS)
    closed: bool  # the person chose Finish later
    finished: bool  # the person pressed the last button


def walkthrough(ws: Any, cfg: Any, found: list[Step], reading_state: str | None = None) -> Walkthrough:
    """Where the walkthrough stands. It opens by itself while the person is partway through it (a new start, or one
    left by closing the window), and never after they pressed Finish later or its last button, or once every step that
    counts is done or skipped: what is left then waits on Today's setup line and its lines, never as a forced return.
    Never on the sandbox workspaces. It resumes at the screen kept from the last visit, else at the first one with a
    step still to do; a new start, where nothing was done or skipped and no screen was ever kept, opens on Welcome,
    shown once: pressing Start keeps the next screen. `reading_state` is the first reading's state (`reading`): the wait
    for it is where it resumes only while it is working."""
    mine = _walkthrough_state(_state(ws))
    closed, ended, started = bool(mine.get("closed")), bool(mine.get("finished")), bool(mine.get("started"))
    step = mine.get("step")
    kept = step in WALKTHROUGH_STEPS
    if not kept:
        todo = next((s for s in found if s.counted and not (s.done or s.skipped)), None)
        step = todo.group if todo else "done"
        if not started and not any(s.done or s.skipped for s in found if s.counted):
            step = "welcome"
    # A skipped screen the person opened themselves, after leaving it out, is where it resumes: they came back to it.
    opened = kept and _opened_after_skip(found, step, mine.get("skipped_then"))
    # A screen the person skipped is never where it resumes otherwise (a step left out on purpose is not brought back by
    # the app), nor is the wait for the first reading when nothing is being read: it goes on to the next screen, up to
    # the last.
    while step in WALKTHROUGH_STEPS and step != WALKTHROUGH_STEPS[-1] and not opened:
        passed = (
            reading_state is not None and reading_state != "working" if step == "reading" else _left_out(found, step)
        )
        if not passed:
            break
        step = WALKTHROUGH_STEPS[WALKTHROUGH_STEPS.index(step) + 1]
    return Walkthrough(
        open=not cfg.workspace.demo and not (closed or ended or finished(found)),
        step=step,
        closed=closed,
        finished=ended,
    )


def _opened_after_skip(found: list[Step], screen: str, skipped_then: Any) -> bool:
    """Whether the screen's counted steps were all already left out when the person moved to it: they opened a skipped
    screen themselves, rather than leaving it out after they were there."""
    here = [s.id for s in found if s.counted and s.group == screen]
    return bool(here) and _left_out(found, screen) and isinstance(skipped_then, list) and set(here) <= set(skipped_then)


def _left_out(found: list[Step], screen: str) -> bool:
    """Whether the screen's counted steps were all skipped by the person (and it has at least one)."""
    here = [s for s in found if s.counted and s.group == screen]
    return bool(here) and all(s.skipped and not s.done for s in here)


def not_reached(ws: Any, screen: str) -> bool:
    """Whether the person is partway through the walkthrough and has not got to this screen yet: it was shown and not
    closed or finished, and the screen it is on comes before this one. What a later screen is about is not raised on
    Today meanwhile."""
    mine = _walkthrough_state(_state(ws))
    # The furthest screen the person got to: going back to an earlier one, or opening one again, never hides a later
    # screen's lines that Today was already showing.
    kept = mine.get("reached", mine.get("step"))
    if not mine.get("started") or mine.get("closed") or mine.get("finished") or kept not in WALKTHROUGH_STEPS:
        return False
    return WALKTHROUGH_STEPS.index(kept) < WALKTHROUGH_STEPS.index(screen)


def keep_walkthrough(ws: Any, step: str | None = None, closed: bool | None = None, ended: bool | None = None) -> None:
    """Keep where the walkthrough stands: the screen the person is on, that they closed it for now (it then stays closed
    until they open it again), or that they finished it."""
    if step is not None and step not in WALKTHROUGH_STEPS:
        raise StoreError(f"there is no walkthrough screen {step}")
    with _changing(ws) as state:
        mine = dict(state["walkthrough"]) if isinstance(state.get("walkthrough"), dict) else {}
        if step is not None:
            mine["step"], mine["started"] = step, True
            # What was left out when the person moved here, so a screen skipped before it was opened is known as opened
            # by the person (`walkthrough`), and the furthest screen reached (`not_reached`).
            mine["skipped_then"] = list(state.get("skipped", []))
            reached = mine.get("reached", step)
            if reached not in WALKTHROUGH_STEPS or WALKTHROUGH_STEPS.index(step) > WALKTHROUGH_STEPS.index(reached):
                reached = step
            mine["reached"] = reached
        if closed is not None:
            mine["closed"] = closed
        if ended is not None:
            mine["finished"] = ended
        state["walkthrough"] = mine


def addons_off(ws: Any, cfg: Any) -> list[str]:
    """Add-ons the person installed on this computer (in the workspace's plugins folder or as packages) that aren't
    turned on. The ones that come with the app aren't the person's to decide about here."""
    from engine.plugin_manifest import declared_plugins, shipped_plugins

    enabled = set(cfg.workspace.plugins.enabled)
    try:
        installed = {m.name for m in declared_plugins(ws.config_dir, None)}
    except Exception:  # an add-on whose manifest doesn't read is listed on the Add-ons screen, not here
        return []
    return sorted(installed - enabled - shipped_plugins())


def decide_addons(ws: Any, names: list[str]) -> None:
    """Remember that the person chose about these add-ons (turned on, turned off or left off), so the add-ons step
    stops asking about them."""
    with _changing(ws) as state:
        state["addons_decided"] = sorted(set(state.get("addons_decided", [])) | set(names))


def _template_in_use(ws: Any, cfg: Any) -> bool:
    from engine import templates

    try:
        return templates.in_use(ws, list(cfg.workspace.plugins.enabled)) is not None
    except templates.TemplateError:
        return False


def _pm_named(cfg: Any, view: Any) -> bool:
    """The PM is a person record with a name: the one place their name is kept."""
    person = view.get("person", cfg.workspace.user.person) if cfg.workspace.user.person else None
    return person is not None and bool(str(person.data.get("full_name", "")).strip())


def skip(ws: Any, step: str, skipped: bool = True) -> None:
    """Skip a step for now, or bring it back."""
    with _changing(ws) as state:
        names = [s for s in state.get("skipped", []) if s != step]
        state["skipped"] = [*names, step] if skipped else names


def template_applied(ws: Any, template: str) -> None:
    with _changing(ws) as state:
        state["template"] = template


# ---- folders ---------------------------------------------------------------------------------------------------------


def check_backup_folder(ws: Any, raw: str, drives: Iterable[CloudFolder] = ()) -> FolderCheck:
    """Whether a folder can take backups: a full path, there now, outside the workspace, and writable. `drives` are the
    cloud drives to look for: a folder inside one of them is a real copy, whichever disk it is on."""
    text = raw.strip()
    if not text:
        return FolderCheck(raw, False, "Choose a folder.")
    folder = Path(text).expanduser()
    if not folder.is_absolute():
        return FolderCheck(raw, False, "Give the folder's full path.")
    folder = folder.resolve()
    if problem := folder_rules.system_folder_problem(folder):
        return FolderCheck(str(folder), False, problem)
    root = ws.root.resolve()
    if folder == root or folder.is_relative_to(root) or root.is_relative_to(folder):
        return FolderCheck(str(folder), False, "Choose a folder somewhere else, so the backup is a real copy.")
    if not folder.is_dir():
        return FolderCheck(str(folder), False, "That folder isn't there. Connect the drive, or create the folder.")
    # A name of its own for each check: two checks of one folder at once (as the path is typed, and as the step is left)
    # must not remove each other's file and read as a folder that can't be written.
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".thimbleby-write-test-"):
            pass
    except OSError:
        return FolderCheck(str(folder), False, "This app can't write in that folder.")
    free = shutil.disk_usage(folder).free / (1024 * 1024)
    lost_together = folder_rules.same_disk(folder, root) and not cloud_folders.holds(drives, Path.home(), folder)
    return FolderCheck(str(folder), True, None, round(free, 1), lost_together)


def _is_app(folder: Path) -> bool:
    """Whether this is a Mac's app: a folder on the disk, and one thing to open to the person looking at it."""
    return folder.suffix.lower() == ".app" and os.path.isdir(folder / "Contents")


def list_folders(raw: str | None, files: str | None = None, top: bool = False) -> FolderList:
    """The folders inside one folder on this computer, to pick a backup or synced folder, and with `files` (endings
    such as `.ics`, separated by commas) the files that end that way, to pick a file. Hidden ones are left out, and so
    are a Mac's apps. Only offered when the app runs on the person's own computer. With `top`, the level above every way
    down: the home folder and the other drives (a USB drive, a second disk, a network share) to start down from."""
    if top:
        home = Path.home().resolve()
        places = [(home.name, str(home), True), *((n, p, False) for n, p in folder_rules.other_drives())]
        return FolderList("", None, top=True, places=places)
    folder = Path(raw).expanduser() if raw else Path.home()
    endings = tuple(e.strip().lower() for e in (files or "").split(",") if e.strip())
    try:
        folder = folder.resolve(strict=True)
        if problem := folder_rules.system_folder_problem(folder):
            raise StoreError(problem)
        inside = [p for p in folder.iterdir() if not p.name.startswith(".")]
        names = sorted((p.name for p in inside if p.is_dir() and not _is_app(p)), key=str.lower)
        found = sorted(
            (p.name for p in inside if endings and p.is_file() and p.name.lower().endswith(endings)), key=str.lower
        )
    except OSError as err:
        raise StoreError(f"that folder can't be opened: {err.strerror or err}") from None
    way = folder_rules.trail(folder)
    # Up is the step before this one in the way down, so it never leads into a folder the computer keeps for itself.
    parent = way[-2][1] if len(way) > 1 else None
    try:
        at_home = folder == Path.home().resolve()
    except (OSError, RuntimeError):
        at_home = False
    return FolderList(str(folder), parent, names[:500], found[:500], at_home, way)


def make_folder(inside: str, name: str) -> Path:
    """A new folder with this name inside another the person is looking at, which must be one the chooser can show. The
    name is one plain folder name, without separators or a dot at the start. Raises StoreError, in plain words."""
    cleaned = name.strip()
    if not cleaned or cleaned in (".", "..") or any(c in cleaned for c in '/\\:*?"<>|\0') or cleaned.startswith("."):
        raise StoreError("Give the folder a plain name, without slashes or a dot at the start.")
    if len(cleaned) > 100:
        raise StoreError("A folder's name can have at most 100 characters.")
    try:
        base = Path(inside).expanduser().resolve(strict=True)
    except OSError:
        raise StoreError("That folder can't be opened.") from None
    if problem := folder_rules.system_folder_problem(base):
        raise StoreError(problem)
    target = base / cleaned
    if target.exists():
        raise StoreError("There is already a folder or file with that name there.")
    try:
        target.mkdir()
    except OSError as err:
        raise StoreError(f"A folder couldn't be made there: {err.strerror or err}") from None
    return target


# ---- AI accounts -----------------------------------------------------------------------------------------------------


#: What an example model can be for, in the catalog's `model_roles`: the one chosen first, a stronger one, the
#: strongest, a faster one.
MODEL_ROLES = ("recommended", "stronger", "strongest", "faster")


def known_endpoints() -> list[dict[str, Any]]:
    """The kinds of AI account the Add account screen offers, from the product's catalog: id, name, adapter,
    base_url, key_url, signup_url, credit_url, install_url, needs_key, local, data_path (with its detail and host),
    recommended, alternative, allowed_data,
    settings (a new account's starting provider settings), model_examples with model_roles (what each is for) and
    model_labels (its display name; only for an example the entry lists), model_deep (the example its preset
    names for harder work), free_way (a line on its limits, only for a kind that costs nothing), tier_presets (the
    model family and effort each tier takes, by tier name), prove_lockdown (an agent whose program
    names no option that turns its tools off: it is held until its check shows they are), a note and an optional
    one-line summary for its card, and context_hint (where a program on the person's computer sets how much a model
    holds at once).
    Entries missing an id, a name or an adapter are left out. At most one entry is the recommended one and at most one
    the alternative: the first marked, so the guide never offers two."""
    data = _catalog()
    if data is None:
        return []
    found = []
    marked = {"recommended": False, "alternative": False}
    for e in data.get("endpoints", []):
        if not (isinstance(e, dict) and e.get("id") and e.get("name") and e.get("adapter")):
            continue
        # Only a hosted service that takes a key can be offered up front: its steps are an account, credit and a key.
        offered = bool(e.get("needs_key")) and bool(e.get("base_url")) and not e.get("local")
        picks = {"recommended": offered and bool(e.get("recommended")) and not marked["recommended"]}
        picks["alternative"] = (
            offered and bool(e.get("alternative")) and not marked["alternative"] and not picks["recommended"]
        )
        for flag, taken in picks.items():
            marked[flag] = marked[flag] or taken
        levels = [str(x) for x in e.get("allowed_data") or ["open"] if str(x) in ("open", "internal", "restricted")]
        examples = [str(m) for m in e.get("model_examples") or []]
        presets = clean_presets(e.get("tier_presets"))
        # The example the entry's preset names for harder work, so a new account starts its learning on it.
        deep = match_family(presets["deep"]["family"], examples) if "deep" in presets and examples else None
        found.append(
            {
                "id": str(e["id"]),
                "name": str(e["name"]),
                "adapter": str(e["adapter"]),
                "base_url": str(e.get("base_url") or ""),
                "key_url": str(e.get("key_url") or ""),
                "signup_url": str(e.get("signup_url") or ""),
                "credit_url": str(e.get("credit_url") or ""),
                "install_url": str(e.get("install_url") or ""),
                "needs_key": bool(e.get("needs_key", False)),
                "local": bool(e.get("local", False)),
                **_path_fields(e),
                "recommended": picks["recommended"],
                "alternative": picks["alternative"],
                "allowed_data": levels or ["open"],
                "settings": dict(e.get("settings") or {}),
                "program": str(e.get("program") or ""),
                "model_examples": examples,
                "model_roles": {
                    str(name): str(role)
                    for name, role in (e.get("model_roles") if isinstance(e.get("model_roles"), dict) else {}).items()
                    if str(name) in examples and str(role) in MODEL_ROLES
                },
                "model_labels": {
                    str(name): str(label).strip()
                    for name, label in (
                        e.get("model_labels") if isinstance(e.get("model_labels"), dict) else {}
                    ).items()
                    if str(name) in examples and str(label).strip()
                },
                "model_optional": bool(e.get("model_optional", False)),
                "prove_lockdown": bool(e.get("prove_lockdown", False)),
                "tested_versions": cleaned_tested(e.get("tested_versions")),
                "update_hint": str(e.get("update_hint") or "").strip(),
                "tier_presets": presets,
                "model_deep": deep,
                "note": str(e.get("note") or ""),
                "summary": str(e.get("summary") or ""),
                "free_way": str(e.get("free_way") or "").strip(),
                "context_hint": str(e.get("context_hint") or "").strip(),
            }
        )
    return found


def _path_fields(entry: dict[str, Any]) -> dict[str, Any]:
    """A kind's data path, from its address or its declaration (design 6.16), as the fields the API carries."""
    from engine.ai.data_path import of_entry

    found = of_entry(entry)
    return {"data_path": found.path, "data_path_detail": found.detail, "data_path_host": found.host}


_catalog_kept: tuple[tuple[int, int], dict[str, Any]] | None = None


def _catalog() -> dict[str, Any] | None:
    """The catalog's contents, parsed again only when the file changed; None when it can't be read."""
    global _catalog_kept
    try:
        stat = CATALOG.stat()
        mark = (stat.st_mtime_ns, stat.st_size)
        if _catalog_kept is not None and _catalog_kept[0] == mark:
            return _catalog_kept[1]
        data = load_yaml(CATALOG.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    _catalog_kept = (mark, data)
    return data


#: How long a look for installed programs is trusted when nobody asked to look again.
PROGRAM_LOOK_SECONDS = 30.0
_programs_lock = threading.Lock()
_programs_seen: tuple[float, dict[str, bool]] | None = None
_programs_thread: threading.Thread | None = None


def _programs_wanted() -> list[str]:
    return sorted({e["program"] for e in known_endpoints() if e["program"]})


def _look_for_programs() -> dict[str, bool]:
    """Whether each program the catalog's apps need is on this computer, found as a run finds it (`resolve_program`:
    the app's own path, then the usual install folders, so a Finder-started app sees what a terminal does without
    reading the person's shell path). Looking walks the system's program folders, which is slow on some computers, so
    the answer is kept and shared by whoever asks while it is being made."""
    from engine.ai.adapters.cli_agent import resolve_program

    global _programs_seen
    with _programs_lock:
        found = {name: resolve_program(name) is not None for name in _programs_wanted()}
        _programs_seen = (time.monotonic(), found)
        return found


def installed_programs(*, recheck: bool = False) -> dict[str, bool]:
    """Which of the apps' programs are on this computer. The look runs once, in the background, when the app starts
    (`warm_programs`); a later ask gets that answer, and only an explicit re-check (or an answer older than
    `PROGRAM_LOOK_SECONDS`) looks again."""
    seen = _programs_seen
    if not recheck and seen is not None and time.monotonic() - seen[0] < PROGRAM_LOOK_SECONDS:
        return seen[1]
    if not recheck and _programs_thread is not None and _programs_thread.is_alive():
        with _programs_lock:  # the look under way answers this ask too
            seen = _programs_seen
        if seen is not None:
            return seen[1]
    return _look_for_programs()


def warm_programs() -> None:
    """Start the look for installed programs in the background, so no screen waits for it."""
    global _programs_thread
    if _programs_thread is not None and _programs_thread.is_alive():
        return
    _programs_thread = threading.Thread(target=_look_for_programs, name="program-look", daemon=True)
    _programs_thread.start()


def wait_for_programs() -> None:
    """Wait for the look started by `warm_programs` (for tests)."""
    if _programs_thread is not None:
        _programs_thread.join()


def forget_programs() -> None:
    """Drop the kept answer (for tests)."""
    global _programs_seen, _programs_thread
    wait_for_programs()
    _programs_seen = None
    _programs_thread = None


def endpoint(endpoint_id: str) -> dict[str, Any] | None:
    return next((e for e in known_endpoints() if e["id"] == endpoint_id), None)


#: What the screen says when a service's model list can't be read, by the kind of failure.
LIST_PROBLEMS = {
    "auth": "That key wasn't recognized. Check that it was copied whole and is still active.",
    "no_key": "This service needs a key.",
    "unsupported": f"{UNSUPPORTED_PLAIN}. {UNSUPPORTED_ADVICE}.",
    "quota": "The service says the account has no credit or has reached its limit.",
    "no_allowed_model": "The service's privacy or guardrail settings for this account allow no model to answer. "
    "Change those settings at the service, or pick another model.",
    "rate_limited": "The service asked to wait a moment. Try again shortly.",
    "timeout": "The service didn't answer in time. Try again.",
    "provider_down": "The service couldn't be reached. Check the address, or start it if it runs on this computer.",
    "offline": "There is no network connection. Check it, then try again.",
    "certificate": f"{CERTIFICATE_PLAIN}. {CERTIFICATE_ADVICE}.",
    "invalid_output": "The service answered, but not with a model list. Check the address.",
}


#: Where the words differ for a hosted service (a key and an address that are the app's own): there is nothing to start
#: and no address to check, so the advice is the internet connection and, for no credit, the billing page.
HOSTED_LIST_PROBLEMS = {
    "quota": "The account has no credit left. Add credit on the service's billing page, then paste the key again.",
    "provider_down": "The service couldn't be reached. Check your internet connection, then try again.",
    "timeout": "The service didn't answer in time. Check your internet connection, then try again.",
    "offline": "There is no internet connection. Check it, then try again.",
}


def address_problem(address: str) -> str | None:
    """Why an address a person typed for a service isn't one (not a web address at all), or None. The service is not
    reached to say so."""
    from urllib.parse import urlsplit

    text = address.strip()
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or re.search(r"\s", text):
        return "That isn't a web address. It starts with https:// (or http:// for one on this computer)."
    return None


def unprotected_problem(address: str, accepted: bool) -> tuple[str, str] | None:
    """Why an account's address can't be used as it stands, as (kind, words), or None: over plain http a key and
    everything the assistant reads can be read on the way. On the person's own network that is theirs to accept
    (`own_network`); anywhere else it is refused (`needs_https`)."""
    from engine.ai.data_path import NETWORK, unprotected
    from engine.route_words import said

    far = unprotected(address)
    if far is None or (far == NETWORK and accepted):
        return None
    if far == NETWORK:
        return "own_network", said("routes.address_on_own_network_isnt_protected")
    return "needs_https", said("routes.address_needs_https")


def unaccepted(provider: Any) -> str | None:
    """How far a saved account's address sends its material unencrypted, while nobody accepted that: `network`,
    `service` or None. The account keeps working; its row says what to change."""
    from engine.ai.data_path import NETWORK, unprotected

    far = unprotected(provider.base_url)
    return None if far == NETWORK and provider.accepted_unencrypted else far


def account_address_problems(before: Any, after: Any) -> list[tuple[str, str, str]]:
    """The accounts a save adds, or gives another address, whose address can't be used as it stands: (account, kind,
    words). An account that already has its address keeps working."""
    found = []
    for name, provider in after.ai.providers.items():
        old = before.ai.providers.get(name)
        if not provider.base_url or (old is not None and old.base_url == provider.base_url):
            continue
        if problem := unprotected_problem(provider.base_url, provider.accepted_unencrypted):
            found.append((name, *problem))
    return found


def list_problem(entry: dict[str, Any], kind: str, base_url: str = "") -> str:
    """What the screen says about a failure to list a service's models, in words that fit the kind of account. For an
    address the person typed, a service that can't be reached is named by its host."""
    hosted = entry["needs_key"] and bool(entry["base_url"]) and not entry["local"]
    if hosted and kind in HOSTED_LIST_PROBLEMS:
        return HOSTED_LIST_PROBLEMS[kind]
    if kind == "provider_down" and not entry["base_url"]:
        from urllib.parse import urlsplit

        host = urlsplit(base_url.strip()).hostname
        if host:
            return (
                f"Couldn't reach {host}. Check the address and that this computer is online; "
                "if it runs on this computer, start it first."
            )
    return LIST_PROBLEMS.get(kind, "The service answered with an error. Check the address and the key.")


def list_models_kind(
    entry: dict[str, Any], base_url: str, key: str | None
) -> tuple[list[tuple[str, Any]], str | None, str | None]:
    """Ask a service for its models with a key that isn't saved yet: the models (id and what the service says about
    each, sorted by id), a problem in plain words, and the kind of failure behind it (the keys of `LIST_PROBLEMS`).
    Nothing is kept."""
    from engine.config.schema import ProviderSettings

    if entry["needs_key"] and not key:
        return [], LIST_PROBLEMS["no_key"], "no_key"
    settings = ProviderSettings.model_validate(
        {**entry["settings"], "adapter": entry["adapter"], "base_url": base_url, "timeout_seconds": 15}
    )
    return list_models_of_kind(entry, settings, key)


def list_models(entry: dict[str, Any], base_url: str, key: str | None) -> tuple[list[tuple[str, Any]], str | None]:
    """`list_models_kind` without the kind of failure."""
    found, problem, _ = list_models_kind(entry, base_url, key)
    return found, problem


def list_models_of_kind(
    entry: dict[str, Any], settings: Any, key: str | None
) -> tuple[list[tuple[str, Any]], str | None, str | None]:
    """The same answer for an account's own settings (a saved account, or the ones just built for a new one), with the
    kind of failure."""
    from engine.ai.adapters import make_adapter
    from engine.ai.task import AiError

    try:
        adapter = make_adapter(entry["adapter"], settings, key)
        if not hasattr(adapter, "list_models"):
            return [], None, None  # this kind of account doesn't list models: the person names one
        models = adapter.list_models()
    except AiError as err:
        return [], list_problem(entry, err.kind, settings.base_url or ""), err.kind
    return sorted(models.items()), None, None


def list_models_of(entry: dict[str, Any], settings: Any, key: str | None) -> tuple[list[tuple[str, Any]], str | None]:
    """`list_models_of_kind` without the kind of failure."""
    found, problem, _ = list_models_of_kind(entry, settings, key)
    return found, problem


SECRET_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")


def secret_name(*parts: str) -> str:
    """A safe file name for a kept secret, made from the words that say what it is for (a source's id and a field's
    name, say): lowercase letters, digits and dashes."""
    return "-".join(w for w in re.sub(r"[^a-z0-9]+", "-", " ".join(parts).lower()).split("-") if w)


def secret_path(ws: Any, name: str) -> Path:
    """Where a secret of that name is kept on this computer: the workspace's private keys folder."""
    if not SECRET_NAME.fullmatch(name):
        raise StoreError("a kept secret's name is lowercase letters, digits and dashes")
    return ws.private_dir / "keys" / name


def keep_secret(ws: Any, name: str, value: str, *, owner: str | None = None, forever: bool = False) -> str:
    """Keep a pasted password, key or private address in the workspace's private folder on this computer, readable only
    by this user. Returns the reference the setting holds. Keeping a name again replaces what was kept. `owner` says
    what it was kept for (`source:<id>`, `ai:<account>`), so removing that takes it away too; `forever` marks one
    that is never removed (the backup key). Both are noted in `engine.kept_secrets`."""
    if not value.strip():
        raise StoreError("there is nothing to keep")
    path = secret_path(ws, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    write_whole(path, value.strip() + "\n", mode=0o600)
    from engine import kept_secrets

    kept_secrets.record(ws, name, owner=owner, forever=forever)
    return f"file:{path.resolve()}"


def kept_here(ws: Any, reference: str | None) -> bool:
    """Whether a secret reference points at a file this app keeps in its own private folder."""
    from engine.secrets import own_kept

    scheme, _, where = own_kept(reference or "", ws.private_dir).partition(":")
    if scheme != "file" or not where:
        return False
    try:
        return Path(where).expanduser().resolve().parent == (ws.private_dir / "keys").resolve()
    except OSError:
        return False


def secret_where(ws: Any, reference: str | None) -> tuple[str, str | None]:
    """Where a secret reference is read from, for a screen: ("none", None) for no reference, ("kept", None) for a value
    this app keeps in its own private folder, ("env", variable name), ("file", path) or ("other", None)."""
    if not reference:
        return "none", None
    if kept_here(ws, reference):
        return "kept", None
    scheme, _, name = reference.partition(":")
    return (scheme, name) if scheme in ("env", "file") else ("other", None)


def unused_secret_name(ws: Any, name: str) -> str:
    """The name, or the name with the next free number, that no kept secret has yet. A pasted value is kept under a
    name of its own, so a refused save never touches the value in use, and Undo's earlier reference still works."""
    if not secret_path(ws, name).exists():
        return name
    return next(f"{name}-{n}" for n in itertools.count(2) if not secret_path(ws, f"{name}-{n}").exists())


def secret_reference(ws: Any, name: str) -> str:
    """The reference a setting holds for the secret kept under this name."""
    return f"file:{secret_path(ws, name).resolve()}"


def key_name(ws: Any, account: str) -> str:
    """The unused name a pasted AI key for this account is kept under (see `unused_secret_name`)."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", account):
        raise StoreError("an account's name is lowercase letters, digits and dashes")
    return unused_secret_name(ws, account)


def keep_key(ws: Any, account: str, key: str) -> str:
    """Keep a pasted AI key (see `keep_secret`), under the account's name. Returns the reference `ai.yaml` holds."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", account):
        raise StoreError("an account's name is lowercase letters, digits and dashes")
    return keep_secret(ws, account, key, owner=f"ai:{account}")
