"""Test-run speedups that change no result: the same data comes back, only sooner. Each one keys what it keeps on
everything the answer depends on, and falls back to the real call whenever it can't. `install()` runs once, from
conftest, before the product's modules are imported."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import typing
from datetime import UTC, datetime
from pathlib import Path


def install() -> None:
    _remember_installed_plugins()
    _share_route_validators()
    _copy_prepared_workspaces()


# ---- installed plugins -----------------------------------------------------------------------------------------------


def _remember_installed_plugins() -> None:
    """Every settings load and every plugin host asks which add-ons are installed, and each ask reads every installed
    package's entry-point file. The answer is kept until a folder on the import path, or an installed package's entry
    file, changes (a test that installs one gets a fresh answer)."""
    import importlib.metadata as metadata
    import os

    original = metadata.entry_points
    kept: dict = {}

    def signature() -> tuple:
        parts = []
        for entry in sys.path:
            try:
                parts.append((entry, os.stat(entry or ".").st_mtime_ns))
                with os.scandir(entry or ".") as children:
                    for child in children:
                        if child.name.endswith((".dist-info", ".egg-info")):
                            try:
                                parts.append(
                                    (child.name, os.stat(os.path.join(child.path, "entry_points.txt")).st_mtime_ns)
                                )
                            except OSError:
                                parts.append((child.name, None))
            except OSError:
                parts.append((entry, None))
        return tuple(parts)

    def entry_points(**params):
        if set(params) != {"group"}:
            return original(**params)
        key = (params["group"], signature())
        if key not in kept:
            kept.clear()
            kept[key] = original(**params)
        return kept[key]

    metadata.entry_points = entry_points


# ---- the web framework's validators ----------------------------------------------------------------------------------


def _share_route_validators() -> None:
    """Every test that builds the app registers the same few hundred routes, and the web framework builds a validator
    for each parameter and response again. A validator holds no per-app state, so one built for the same type, field
    settings and config is reused for the rest of the process. A type or setting that can't be keyed is built afresh."""
    try:
        from fastapi._compat import v2
        from pydantic import TypeAdapter
        from pydantic.fields import FieldInfo
    except ImportError:
        return
    if getattr(v2, "TypeAdapter", None) is not TypeAdapter:
        return
    kept: dict = {}

    def keyed(part):
        if isinstance(part, FieldInfo):
            return ("field", repr(part))
        hash(part)
        return part

    def shared_adapter(tp, *args, config=None, **kwargs):
        if args or kwargs or typing.get_origin(tp) is not typing.Annotated:
            return TypeAdapter(tp, *args, config=config, **kwargs)
        try:
            key = (tuple(keyed(part) for part in typing.get_args(tp)), None if config is None else repr(config))
            hash(key)
        except TypeError:
            return TypeAdapter(tp, config=config)
        if key not in kept:
            kept[key] = TypeAdapter(tp, config=config)
        return kept[key]

    v2.TypeAdapter = shared_adapter


# ---- workspaces ------------------------------------------------------------------------------------------------------


def _copy_prepared_workspaces() -> None:
    """A workspace made from a template is the same every time: config and data copied, then the data loaded and
    written back. The first one for a template (and git setting) is made for real; later ones are copies of its folder.
    The template's files are part of the key, so a test that changes the template gets a new one. So is the minute it
    is made in: loading stamps every record's ledger entry with the time, which decides when each was made, so a test
    that moves the date (or runs later) gets a workspace stamped at its own time, never a copy from another clock; and
    so is the app's version, which a workspace notes as the one it was made by, so a test that runs as another version
    leaves nothing to the others. A copy is used only when its making ended by the time of the clock that asks, so
    nothing in it is stamped after now (a clock frozen earlier in the same minute gets one made afresh)."""
    import engine.workspace as module
    from engine import update_offer

    # Git may run its upkeep in the background after a commit, changing files under .git while a prepared folder is
    # copied; tests turn that upkeep off so a copy never races it.
    os.environ.update(
        {
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "maintenance.auto",
            "GIT_CONFIG_VALUE_0": "false",
            "GIT_CONFIG_KEY_1": "gc.auto",
            "GIT_CONFIG_VALUE_1": "0",
        }
    )
    original = module.init_workspace
    scratch = tempfile.TemporaryDirectory(prefix="cockpit-prepared-")
    atexit.register(scratch.cleanup)
    prepared: dict = {}

    def template_files(template: Path) -> tuple:
        return tuple(
            (path.relative_to(template).as_posix(), path.stat().st_mtime_ns, path.stat().st_size)
            for path in sorted(template.rglob("*"))
            if path.is_file()
        )

    def init_workspace(
        path,
        *,
        template=None,
        git=True,
        you=None,
        name=None,
        assistant=None,
        history=False,
        personal=True,
        addons=(),
        leave_out_unloaded=False,
    ):
        if template is None or you or name or assistant:
            return original(
                path,
                template=template,
                git=git,
                you=you,
                name=name,
                assistant=assistant,
                history=history,
                personal=personal,
                addons=addons,
                leave_out_unloaded=leave_out_unloaded,
            )
        root = Path(path).expanduser().resolve()
        if root.exists() and any(root.iterdir()):
            return original(path, template=template, git=git, history=history, leave_out_unloaded=leave_out_unloaded)
        now = datetime.now(UTC)
        minute = now.replace(second=0, microsecond=0)
        key = (
            Path(template).resolve(),
            git,
            history,
            leave_out_unloaded,
            template_files(Path(template)),
            minute,
            update_offer.current_version(),
        )
        if key not in prepared or prepared[key][1] > now:
            prepared[key] = (
                original(
                    Path(tempfile.mkdtemp(dir=scratch.name)) / "ws",  # its own folder, even after one that failed
                    template=template,
                    git=git,
                    history=history,
                    leave_out_unloaded=leave_out_unloaded,
                ).root,
                datetime.now(UTC),  # when its last entry can have been stamped, not when its making began
            )
        root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            prepared[key][0], root, dirs_exist_ok=True, symlinks=True, ignore=shutil.ignore_patterns("*.lock")
        )
        return module.Workspace(root)

    module.init_workspace = init_workspace
    for loaded in list(sys.modules.values()):
        if getattr(loaded, "init_workspace", None) is original:
            loaded.init_workspace = init_workspace
