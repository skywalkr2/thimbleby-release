"""The `thimbleby` command."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from engine import gc_policy
from engine.config import ConfigError
from engine.config import current as config_current
from engine.folder_names import DEFAULT_FOLDER, FORMER_FOLDER
from engine.folder_rename import apply_agreed
from engine.folders import remove as remove_folder
from engine.legacy_names import PERSON_DIR, person_file, workspace_from_env
from engine.local_guards import local_address_problem, local_origin
from engine.made_up import made_up_hidden
from engine.state_file import write_whole
from engine.storage import Store, StoreError
from engine.storage.export import commit_export, export_data, import_data, values_left_out
from engine.storage.lease import Lease, LeaseHeld
from engine.workspace import Workspace, WorkspaceError, init_workspace, resolve
from engine.yaml_load import load_yaml

STALE_BUILD = "The web screens are out of date. Run: npm --prefix web run build"
NO_WEB_TOOLS = (
    "The web screens aren't built in this copy, and their tools aren't installed. "
    "Run: npm --prefix web install && npm --prefix web run build"
)
TEMP_FOLDER = "This folder is emptied when the computer restarts. Keep workspaces in your home folder."
_TEMP_NAMES = ("/tmp", "/private/tmp")


#: Seconds an idle connection stays open: longer than browsers and test clients keep one, so a connection they
#: reuse is never closed under a request (a save would fail; browsers don't retry it).
KEEP_ALIVE = 75


def repo_root() -> Path:
    """The folder this package was run from, found from the package's own location, not the current directory."""
    return Path(__file__).resolve().parents[1]


def web_build_notice(root: Path) -> str | None:
    """A notice when the built web screens are missing or older than the newest file under `web/src`."""
    source = root / "web" / "src"
    if not source.is_dir():
        return None
    built = root / "web" / "dist" / "index.html"
    if not built.is_file():
        return STALE_BUILD if (root / "web" / "node_modules").is_dir() else NO_WEB_TOOLS
    newest = max((f.stat().st_mtime for f in source.rglob("*") if f.is_file()), default=0.0)
    return STALE_BUILD if newest > built.stat().st_mtime else None


def system_temp_roots() -> tuple[Path, ...]:
    """Folders the computer empties on its own."""
    return tuple(Path(p).resolve() for p in (tempfile.gettempdir(), *_TEMP_NAMES))


def temp_folder_notice(path: Path, roots: Iterable[Path] | None = None) -> str | None:
    """A notice when a workspace folder is inside one of the system's temporary folders."""
    resolved = Path(path).expanduser().resolve()
    for root in system_temp_roots() if roots is None else roots:
        if resolved == Path(root).resolve() or Path(root).resolve() in resolved.parents:
            return TEMP_FOLDER
    return None


#: The names the one command runs under: the current one, and the earlier one for scripts that still use it.
COMMANDS = ("thimbleby", "cockpit")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if argv is None and Path(sys.argv[0]).name in COMMANDS:
        # Run as the command from a source checkout (`uv run thimbleby`): make it work in any folder from now on.
        link_command(repo_root(), Path(sys.executable).parent / Path(sys.argv[0]).name, os.environ, print)
    if not getattr(args, "func", None):
        # `thimbleby` on its own starts the person's workspace: the one used last, or a new one in their home folder.
        args = parser.parse_args(["start"])
    try:
        return args.func(args) or 0
    except (WorkspaceError, ConfigError, StoreError, LeaseHeld) as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="thimbleby", description="Thimbleby")
    sub = p.add_subparsers(metavar="command")

    def ws_arg(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--workspace", "-w", help="workspace folder (default: $THIMBLEBY_WORKSPACE)")

    sp = sub.add_parser("init", help="create a workspace")
    sp.add_argument("path", type=Path)
    sp.add_argument(
        "--from",
        dest="template",
        type=Path,
        help="copy config and data from this workspace. The fictional workspaces are for trying things and for "
        "tests, not for a real start; leave this out to begin with an empty workspace",
    )
    sp.add_argument("--no-git", action="store_true", help="don't make the workspace a git repository")
    sp.add_argument("--you", help="your full name: you become the first person and the workspace's user")
    sp.add_argument("--name", help="the workspace's display name")
    sp.add_argument("--assistant", help="the assistant's display name")
    sp.add_argument(
        "--sync", type=Path, help="a synced folder that already holds the workspace: set this computer up from it"
    )
    sp.add_argument(
        "--key",
        help="with --sync: where this computer keeps the backup key the folder is locked with (env:NAME or file:/path)",
    )
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser(
        "start", help="start your workspace and open it (the default): the one used last, or a new one if there is none"
    )
    sp.set_defaults(func=cmd_start)

    sp = sub.add_parser("open", help="open the running app in the browser, signed in")
    ws_arg(sp)
    sp.add_argument("--print-only", action="store_true", help="print the link and don't open the browser")
    sp.set_defaults(func=cmd_open)

    sp = sub.add_parser("serve", help="run the app on this computer")
    ws_arg(sp)
    sp.add_argument("--host", help="address to listen on (server.host)")
    sp.add_argument("--port", type=int, help="port to listen on (server.port)")
    sp.add_argument("--base-path", help="path to serve under (server.base_path)")
    _open_args(sp)
    sp.set_defaults(func=cmd_serve)

    if not made_up_hidden():
        _add_sandbox(sub)

    sp = sub.add_parser("update", help="bring this source checkout up to date and rebuild the screens")
    ws_arg(sp)
    sp.set_defaults(func=cmd_update)

    sp = sub.add_parser("update-step", help=argparse.SUPPRESS)
    ws_arg(sp)
    sp.add_argument("step", choices=["backup", "check", "restore"])
    sp.add_argument("--version", default=None)
    sp.set_defaults(func=cmd_update_step)

    sp = sub.add_parser("check-secure-connection", help=argparse.SUPPRESS)
    sp.add_argument("host")
    sp.add_argument("port", type=int)
    sp.add_argument("--trust", type=Path, default=None)
    sp.set_defaults(func=cmd_check_secure_connection)

    sp = sub.add_parser("restore", help="make a new workspace from one dated backup folder")
    sp.add_argument("--backup", type=Path, required=True, help="the dated backup folder (it holds the database)")
    sp.add_argument("path", type=Path, help="the new workspace folder; it must not hold any files")
    sp.add_argument(
        "--key",
        help="for an encrypted backup, where its key is kept: env:NAME or file:/path (asked for when left out)",
    )
    sp.add_argument(
        "--files-only",
        action="store_true",
        help="only open an encrypted backup's files into the folder, without making a workspace of them",
    )
    sp.set_defaults(func=cmd_restore)

    sp = sub.add_parser("export", help="write the readable export to data/ and commit it")
    ws_arg(sp)
    sp.add_argument("--no-commit", action="store_true")
    sp.add_argument(
        "--with-secrets",
        action="store_true",
        help="also write the passwords, codes and account numbers the app recognizes in the records (left out "
        "otherwise; the next export takes them out of the files again)",
    )
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("import", help="load an export into an empty workspace database")
    ws_arg(sp)
    sp.add_argument(
        "data_dir", type=Path, nargs="?", help="export folder or synced folder (default: the workspace's data/)"
    )
    sp.set_defaults(func=cmd_import)

    sp = sub.add_parser("sync", help="settle a workspace both computers changed while they couldn't sync")
    ws_arg(sp)
    sp.add_argument("action", choices=["keep"])
    which = sp.add_mutually_exclusive_group(required=True)
    which.add_argument("--here", action="store_true", help="keep this computer's copy; the folder's is backed up")
    which.add_argument("--folder", action="store_true", help="keep the synced folder's copy; this one is backed up")
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("template", help="list, apply or save workspace templates")
    ws_arg(sp)
    sp.add_argument("action", choices=["list", "apply", "save"])
    sp.add_argument("name", nargs="?", help="apply: a starting template's id or a file; save: the file to write")
    sp.add_argument("--title", default="My template", help="save: the template's name")
    sp.add_argument("--description", default="", help="save: one line on what it sets up")
    sp.add_argument("--plugin", action="append", default=[], help="save: a plugin whose settings to include")
    sp.set_defaults(func=cmd_template)

    sp = sub.add_parser("config", help="show the effective configuration")
    ws_arg(sp)
    sp.add_argument("action", choices=["show"])
    sp.set_defaults(func=cmd_config)

    sp = sub.add_parser("takeover", help="take this workspace from a copy that stopped without closing")
    ws_arg(sp)
    sp.add_argument("--force", action="store_true", help="take it even if the other copy still seems to be running")
    sp.set_defaults(func=cmd_takeover)

    sp = sub.add_parser("ai", help="check the AI setup")
    ws_arg(sp)
    sp.add_argument("action", choices=["test"], help="test: one small live call per tier and account")
    sp.set_defaults(func=cmd_ai)

    sp = sub.add_parser("backup", help="copy the workspace to the configured backup folders now")
    ws_arg(sp)
    sp.set_defaults(func=cmd_backup)

    sp = sub.add_parser(
        "erase",
        help="delete a workspace, its history and its backups, after listing exactly what goes",
    )
    ws_arg(sp)
    sp.add_argument(
        "--confirm",
        metavar="NAME",
        help="the workspace folder's name, to say you have read the list (asked for when left out)",
    )
    sp.set_defaults(func=cmd_erase)

    sp = sub.add_parser("install", help="install an add-on from its package file (.whl)")
    ws_arg(sp)
    sp.add_argument("file", type=Path, help="the add-on's package file")
    sp.set_defaults(func=cmd_install)

    sp = sub.add_parser("pack", help="check a pack before asking for it to be published")
    sp.add_argument("action", choices=["check"])
    sp.add_argument(
        "plugin", help="the pack's plugin folder (the one holding plugin.yaml), or an installed plugin's name"
    )
    sp.add_argument("--entry", type=Path, help="its catalog entry (catalog/pack.yaml), to compare with plugin.yaml")
    sp.set_defaults(func=cmd_pack)

    sp = sub.add_parser("evaluate", help="score an AI account on a fictional workspace's cases")
    sp.add_argument("--from", dest="template", type=Path, help="workspace whose evals/ to run (default: --workspace)")
    sp.add_argument(
        "--workspace", "-w", type=Path, help="use this workspace's AI setup, and its evals/ unless --from is given"
    )
    sp.add_argument("--account", help="provider/model to test (default: the configured routine tier)")
    sp.add_argument("--ai-config", type=Path, help="use this ai.yaml instead of the cases' own AI setup")
    sp.add_argument("--runs", type=int, help="runs per case (default: ai.evaluation.runs)")
    sp.add_argument("--case", action="append", dest="only", help="run only this case (repeatable)")
    sp.add_argument(
        "--case-failed",
        type=Path,
        metavar="REPORT",
        help="run only the cases that had a failing run in this report (written by --out); adds to any --case",
    )
    sp.add_argument("--stub", action="store_true", help="answer each case ideally; checks the cases, not a model")
    sp.add_argument(
        "--pairs",
        action="store_true",
        help="run the learning pairs and the day-30 scenario (in pairs/ and scenarios/) instead of the golden cases",
    )
    sp.add_argument(
        "--replays",
        action="store_true",
        help="run the replayed misses (in replays/): the person's own action, scored on the records it leaves",
    )
    sp.add_argument("--json", action="store_true", help="print the report as JSON")
    sp.add_argument(
        "--out",
        type=Path,
        help="also write the JSON report to this file, saved after every case so a stopped run keeps what it did",
    )
    sp.set_defaults(func=cmd_evaluate)

    sp = sub.add_parser("selfcheck", help="run the product's own checks")
    sp.add_argument("--workspace", "-w", help="also scan code against this private workspace's specifics")
    sp.set_defaults(func=cmd_selfcheck)
    return p


def _open_args(sp: argparse.ArgumentParser, default: bool | None = None) -> None:
    which = sp.add_mutually_exclusive_group()
    which.add_argument("--open", dest="open_browser", action="store_true", help="open the app in the browser")
    which.add_argument("--no-open", dest="open_browser", action="store_false", help="don't open the browser")
    sp.set_defaults(open_browser=default)


def _add_sandbox(sub: Any) -> None:
    """Register the sandbox command when its module is in this copy (a source checkout may carry it; an export of the
    code never does), so the core runs the same without it."""
    from importlib.util import find_spec

    if find_spec("engine.sandbox_command") is None:
        return
    from engine.sandbox_command import add_sandbox

    add_sandbox(sub)


def add_plugin(ws: Workspace, plugin: str) -> str:
    """Turn a plugin on in a workspace: a folder holding plugin.yaml is linked into the workspace's plugins/ (copied
    where links aren't allowed); anything else is taken as an installed plugin's name. Returns the plugin's name."""
    from engine.config.yaml_edit import set_key

    source = Path(plugin).expanduser()
    if (source / "plugin.yaml").is_file():
        manifest = load_yaml((source / "plugin.yaml").read_text(encoding="utf-8")) or {}
        name = str(manifest.get("name") or source.resolve().name)
        target = ws.root / "plugins" / name
        target.parent.mkdir(exist_ok=True)
        if target.is_symlink() and target.resolve() != source.resolve():
            raise WorkspaceError(f"This workspace already has another plugin named {name}.")
        if not target.is_symlink():
            if target.exists():
                remove_folder(target)  # an earlier copy: take the plugin as it is now
            try:
                target.symlink_to(source.resolve(), target_is_directory=True)
            except OSError:
                shutil.copytree(source, target)
    elif "/" in plugin or "\\" in plugin or Path(plugin).suffix:
        raise WorkspaceError(f"{plugin} isn't a plugin folder (it has no plugin.yaml) or an installed plugin's name.")
    else:
        name = plugin
    path = ws.config_dir / "workspace.yaml"
    text = path.read_text(encoding="utf-8")
    enabled = list((load_yaml(text) or {}).get("plugins", {}).get("enabled", []))
    if name not in enabled:
        write_whole(path, set_key(text, ["plugins", "enabled"], [*enabled, name]))
    return name


def cmd_install(args: argparse.Namespace) -> int:
    """Install an add-on's package file into this copy of the app, with the same checks as the Add-ons screen's Install:
    pure Python, needs the app already has, nothing outside its own folders. Works the same for a source copy and an
    installed one, and `thimbleby update` keeps it."""
    from engine import addons, pack_install

    path = args.file.expanduser()
    if not path.is_file():
        print(f"thimbleby: there is no file at {path}.", file=sys.stderr)
        return 1
    if args.workspace or workspace_from_env():
        from engine import backup

        # An install or an update changes what the app runs, so the workspace it is for is backed up first.
        ws = resolve(args.workspace)
        backup.backup_before(ws, ws.config())
        addons.activate(ws.config().server.addons_dir)
    else:
        addons.activate()
    try:
        done = pack_install.install(path.read_bytes())
    except pack_install.InstallError as err:
        print(f"thimbleby: {err}.", file=sys.stderr)
        return 1
    print(f"Installed {done.name} {done.version}.")
    print("Turn it on in the app (Add-ons, or the walkthrough's Mail and calendar step); it starts after a restart.")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    from engine.pack_check import check

    report = check(args.plugin, args.entry)
    print("\n".join(report.lines()))
    print("All checks pass." if report.ok else f"{len(report.failed)} check(s) failed.")
    return 0 if report.ok else 1


def cmd_init(args: argparse.Namespace) -> int:
    if args.sync is not None and (args.template or args.you or args.name or args.assistant):
        print(
            "thimbleby: --sync takes everything from the synced folder; leave out --from and the names.",
            file=sys.stderr,
        )
        return 1
    if args.key and args.sync is None:
        print("thimbleby: --key goes with --sync, to open a synced folder locked with a backup key.", file=sys.stderr)
        return 1
    ws = init_workspace(
        args.path,
        template=args.template,
        git=not args.no_git,
        you=args.you,
        name=args.name,
        assistant=args.assistant,
        personal=args.sync is None,
    )
    if args.sync is not None:
        from engine.config.yaml_edit import set_key
        from engine.handover import Refused, open_workspace

        storage = (ws.config_dir / "storage.yaml").read_text(encoding="utf-8")
        storage = set_key(storage, ["sync", "folder"], str(args.sync.expanduser().resolve()))
        if args.key:
            storage = set_key(storage, ["backups", "encrypt"], args.key)
        write_whole(ws.config_dir / "storage.yaml", storage)
        try:
            opened = open_workspace(ws, ws.config())
        except Refused as err:
            print(f"thimbleby: {err}", file=sys.stderr)
            return 1
        if opened.action not in ("loaded", "first"):
            hint = " Give --key with where the backup key is kept (env:NAME or file:/path)." if not args.key else ""
            print(f"thimbleby: the synced folder couldn't be loaded. {opened.message}{hint}", file=sys.stderr)
            return 1
        from engine.handover import release

        release(ws, ws.config())
    store = Store(ws.db_path)
    try:
        count = sum(len(store.read().list(kind)) for kind in store.read().kinds())
    finally:
        store.close()
    if count:
        print(f"Loaded {count} records.")
    if notice := temp_folder_notice(ws.root, system_temp_roots()):
        print(notice, file=sys.stderr)
    print(f"Workspace ready at {ws.root}")
    print(f"Start it with: thimbleby serve --workspace {ws.root}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    from engine.backup import SIGN_INS_NOTE, KeyNeeded, RestoreError, open_files, restore_backup
    from engine.secrets import SecretError, resolve_secret

    key = None
    bring: Callable[..., Any] = open_files if args.files_only else restore_backup
    if args.key:
        try:
            key = resolve_secret(args.key)
        except SecretError as err:
            print(f"thimbleby: the backup's key can't be read: {err}", file=sys.stderr)
            return 1
    try:
        try:
            restored = bring(args.backup, args.path, key)
        except KeyNeeded as err:
            if key is not None or not sys.stdin.isatty():
                print(f"thimbleby: {err} Give --key with where it is kept (env:NAME or file:/path).", file=sys.stderr)
                return 1
            import getpass

            restored = bring(args.backup, args.path, getpass.getpass("Key for this backup: "))
    except RestoreError as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1
    if args.files_only:
        print(f"Opened {restored} files into {args.path}. The backup was not changed.")
        return 0
    root = restored.workspace.root
    print(f"Restored {restored.records} records ({restored.ledger} changes in the log) into {root}")
    if restored.note:
        print(restored.note)
    print(SIGN_INS_NOTE)
    print("The backup was not changed.")
    if notice := temp_folder_notice(root, system_temp_roots()):
        print(notice, file=sys.stderr)
    print(f"Start it with: thimbleby serve -w {root}")
    return 0


#: Runs one command in a folder and returns its exit code and, when asked to capture, what it printed. Updating takes
#: one, so a test can stand in for the real thing.
Runner = Callable[[list[str], Path, bool], tuple[int, str]]

INSTALL_STEP = (
    "This copy of Thimbleby isn't a source checkout, so `thimbleby update` can't update it. To update an installed "
    "copy, run the install step again with the newer package file (docs/install.md):\n"
    "  sh install.sh thimbleby-<version>-py3-none-any.whl                                  # macOS, Linux\n"
    "  powershell -ExecutionPolicy Bypass -File install.ps1 thimbleby-<version>-py3-none-any.whl   # Windows\n"
    "Your workspaces are separate folders and aren't touched."
)
LOCAL_CHANGES = (
    "This copy has changes of its own, so it was not updated. Save or set aside your changes, then run "
    "`thimbleby update` again."
)
NO_NODE = (
    "The screens were not rebuilt: Node (npm) isn't installed. Install Node 22.12 or newer and run `thimbleby update` "
    "again to rebuild them."
)
RESTART_NOTE = "If the app is running, it shows Restart now."


def run_command(command: list[str], cwd: Path, capture: bool) -> tuple[int, str]:
    """Run a command in a folder. Its output shows as it comes, unless it is captured and returned. A program that
    can't be started gives exit code 127."""
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=capture, text=True, check=False)  # noqa: S603
    except OSError as err:
        print(f"thimbleby: couldn't start {command[0]} ({err}).", file=sys.stderr)
        return 127, ""
    return done.returncode, (done.stdout or "") if capture else ""


WORK_NOT_BACK = (
    "Nothing has been deleted, and a backup from before the update is kept on this computer. Start Thimbleby again to "
    "try once more."
)


def update_checkout(
    root: Path,
    run: Runner = run_command,
    which: Callable[[str], str | None] = shutil.which,
    say: Callable[[str], None] = print,
    workspaces: Sequence[Workspace] = (),
) -> int:
    """Bring a source checkout up to date: a fast-forward pull, the Python environment from the lock (keeping add-ons
    installed from the screen), then the web tools and the screens' build. Refuses when the checkout has changes of its
    own. Around the install it takes a copy of each workspace it serves first, opens each once with the new version
    afterwards, and when a step or that check fails it goes back to the commit it started from, installs that
    version's lock again and, when the records had been carried forward, puts the copy back (design 11.7)."""
    from engine import app_update, updating

    if not (root / ".git").exists():
        say(INSTALL_STEP)
        return 1
    code, changes = run(["git", "status", "--porcelain", "--untracked-files=no"], root, True)
    if code != 0:
        say(f"thimbleby: couldn't read the state of {root} (exit code {code}).")
        return 1
    if changes.strip():
        say(f"thimbleby: {LOCAL_CHANGES}")
        return 1
    _, before = run(["git", "rev-parse", "--short", "HEAD"], root, True)
    before = before.strip()
    try:
        for ws in workspaces:
            updating.ensure_closed(ws)
            updating.backup(ws, before)
    except updating.UpdateError as err:
        say(f"thimbleby: {err}")
        return 1
    build: list[tuple[str, list[str]]] = [("Updating the Python environment", ["uv", "sync", "--inexact", "--locked"])]
    npm = which("npm") if (root / "web").is_dir() else None
    if (root / "web").is_dir() and npm:
        build += [
            ("Installing the web tools", [npm, "--prefix", "web", "install"]),
            ("Building the screens", [npm, "--prefix", "web", "run", "build"]),
        ]
    steps: list[tuple[str, list[str]]] = [("Getting the latest version", ["git", "pull", "--ff-only"]), *build]
    total = len(steps) + (1 if workspaces else 0)
    failed: str | None = None
    migrated = False
    for number, (name, command) in enumerate(steps, start=1):
        say(f"[{number}/{total}] {name} ({' '.join(command)})")
        code, _ = run(command, root, False)
        if code != 0:
            failed = f'the step "{name}" failed (exit code {code}). Nothing after it was run.'
            break
    if failed is None and workspaces:
        say(f"[{total}/{total}] Opening each workspace once with the new version")
        migrated = True
        for ws in workspaces:
            code, _ = run(["uv", "run", "thimbleby", "update-step", "check", "-w", str(ws.root)], root, False)
            if code != 0:
                failed = f"the new version couldn't open the workspace in {ws.root} (exit code {code})."
                break
    if failed is not None:
        say(f"thimbleby: {failed}")
        _, now = run(["git", "rev-parse", "--short", "HEAD"], root, True)
        if now.strip() != before:
            say(f"Going back to the version you had ({before}).")
            code, _ = run(["git", "reset", "--hard", before], root, False)
            if code != 0:
                say(f"thimbleby: couldn't go back to {before} (exit code {code}).")
                say(f"In {root}, run `git reset --hard {before}`.")
                return 1
            for _name, command in build:
                run(command, root, False)
        if migrated:
            for ws in workspaces:
                try:
                    said = updating.restore(ws)
                except updating.UpdateError as err:
                    app_update.mark_restore(ws, before)  # nothing opens it until its copy is back
                    say(f"thimbleby: {err} {ws.root} stays closed until it is. {WORK_NOT_BACK}")
                    continue
                if said:
                    app_update.clear_restore(ws)
                    say(f"Put back the copy of {ws.root} made before updating.")
        say("The update was not kept; you have the version you started with.")
        return 1
    if (root / "web").is_dir() and not npm:
        say(NO_NODE)
    _, after = run(["git", "rev-parse", "--short", "HEAD"], root, True)
    after = after.strip()
    say("Already up to date." if before == after else f"Updated from {before} to {after}.")
    say(RESTART_NOTE)
    return 0


def command_folder(env: Mapping[str, str]) -> Path:
    """Where uv puts the commands of the programs it installs, by its own rules: UV_TOOL_BIN_DIR, then XDG_BIN_HOME,
    then the folder beside XDG_DATA_HOME, then `.local/bin` in the home folder."""
    if env.get("UV_TOOL_BIN_DIR"):
        return Path(env["UV_TOOL_BIN_DIR"]).expanduser()
    if env.get("XDG_BIN_HOME"):
        return Path(env["XDG_BIN_HOME"]).expanduser()
    if env.get("XDG_DATA_HOME"):
        return Path(env["XDG_DATA_HOME"]).expanduser().parent / "bin"
    return Path(env.get("HOME") or Path.home()).expanduser() / ".local" / "bin"


def link_command(root: Path, script: Path, env: Mapping[str, str], say: Callable[[str], None]) -> None:
    """From a source checkout on macOS or Linux: link the command in uv's command folder to this checkout's own command,
    so it works in any folder. An installed copy, or a link to another checkout that still exists, is left alone; a
    link to one that is gone is replaced. Says so once, when the link is made. Failing to make it changes nothing."""
    if os.name == "nt" or not (root / ".git").exists() or not script.is_file():
        return
    folder = command_folder(env)
    target = folder / script.name
    if target.is_symlink():
        if target.exists() and target.resolve() == script.resolve():
            return
        if target.exists():
            return  # another checkout's command
    elif target.exists():
        return  # an installed copy
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        target.symlink_to(script.resolve())
    except OSError:
        return
    on_path = str(folder) in (env.get("PATH") or "").split(os.pathsep)
    then = "" if on_path else " Open a new terminal first; if it still isn't found there, run: uv tool update-shell"
    say(f"From now on, `{script.name}` works in any folder (it runs this copy, {root}).{then}")


def update_workspaces(workspace: str | os.PathLike[str] | None) -> list[Workspace]:
    """The workspaces an update serves: the one named, else the one started last on this computer."""
    chosen = workspace or workspace_from_env()
    if chosen:
        return [resolve(chosen)]
    last = last_workspace()
    return [resolve(last)] if last is not None else []


def cmd_update(args: argparse.Namespace) -> int:
    return update_checkout(repo_root(), run_command, shutil.which, workspaces=update_workspaces(args.workspace))


def cmd_check_secure_connection(args: argparse.Namespace) -> int:
    """Open one secure connection as the app's mail connections do and print the server's greeting: how a build check,
    or a person helping someone, sees that this copy of the app trusts what the computer trusts. `--trust` adds one
    certificate file for this check alone. Nothing is sent. Exit 0 when trusted, 2 for a certificate the check refused,
    1 when the server couldn't be reached."""
    from engine import tls

    extra = args.trust.read_text(encoding="utf-8") if args.trust else None
    found = tls.check_connection(args.host, args.port, extra_pem=extra)
    print(f"OpenSSL's own certificate file: {tls.openssl_file_certificates()} certificates (not used)")
    print(f"{found.outcome}: {found.said}")
    return {"trusted": 0, "certificate": 2}.get(found.outcome, 1)


#: How `update-step restore` ends when there is no workspace, so an install script never says records are back.
NOTHING_TO_RESTORE = 3


def cmd_update_step(args: argparse.Namespace) -> int:
    """The steps an installer runs around an install, one at a time: `backup` (with the version it came from), `check`
    and `restore`, for the workspace named or else the one started last (no workspace means nothing to do). Not for
    people to type; install.sh, install.ps1 and `thimbleby update` call them."""
    from engine import app_update, updating

    try:
        spaces = update_workspaces(args.workspace)
        if args.step == "restore" and not spaces:
            return NOTHING_TO_RESTORE
        for ws in spaces:
            if args.step == "backup":
                updating.ensure_closed(ws)
                updating.backup(ws, args.version or "unknown")
            elif args.step == "check":
                updating.check(ws)
            else:
                try:
                    done = updating.restore(ws)
                except updating.UpdateError as err:
                    app_update.mark_restore(ws, str((updating.note(ws) or {}).get("version") or "unknown"))
                    raise updating.UpdateError(f"{err} {ws.root} stays closed until it is. {WORK_NOT_BACK}") from None
                if not done:
                    print("thimbleby: there is no copy to put back.", file=sys.stderr)
                    return 1
                app_update.clear_restore(ws)
    except updating.UpdateError as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1
    return 0


#: The per-person file that remembers the workspace started last, so `thimbleby` alone reopens it.
LAST_FILE = Path(PERSON_DIR) / "last-workspace"


def default_workspace(home: Path) -> Path:
    """The folder `thimbleby` on its own opens when nothing names one: the default folder, or, when only a workspace
    under the folder's earlier name is there, that one (it is never left behind or made over; Today offers to rename
    it)."""
    new, old = home / DEFAULT_FOLDER, home / FORMER_FOLDER
    return old if not new.exists() and _is_workspace(old) else new


def _is_workspace(root: Path) -> bool:
    """Whether the folder is a workspace: it has its settings, or a restore that stopped part way has them."""
    from engine.restore_in_app import half_restored

    return (root / "config").is_dir() or half_restored(root) is not None


def _is_sandbox(root: Path) -> bool:
    """Whether the workspace in `root` is a sandbox of made-up data (`demo: true`), which is never the person's own."""
    try:
        return bool(Workspace(root).config().workspace.demo)
    except (WorkspaceError, ConfigError, OSError):
        return False


def last_workspace() -> Path | None:
    """The workspace started last on this computer, when it still exists, isn't in a temporary folder and isn't a
    sandbox of made-up data."""
    try:
        path = Path(person_file(Path.home(), "last-workspace").read_text(encoding="utf-8").strip())
    except OSError:
        return None
    if not _is_workspace(path) or temp_folder_notice(path) or _is_sandbox(path):
        return None
    return path


def remember_workspace(root: Path) -> None:
    """Remember the workspace just started, for the next `thimbleby` on its own. One in a temporary folder (a test's, or
    one made to try something) is never remembered, so it never becomes the workspace `thimbleby` reopens. Failing to
    write it changes nothing. A sandbox of made-up data is never remembered either: `thimbleby` on its own opens the
    person's own workspace, never the sandbox."""
    if temp_folder_notice(root) or _is_sandbox(root):
        return
    try:
        file = Path.home() / LAST_FILE
        file.parent.mkdir(parents=True, exist_ok=True)
        write_whole(file, str(root) + "\n")
    except OSError:
        pass


def cmd_start(args: argparse.Namespace) -> int:
    """Start the person's workspace with nothing to remember: the one named by the environment, else the one started
    last, else the `Thimbleby` folder in their home folder (an existing `Cockpit` one is still used), made the first
    time (the walkthrough opens there)."""
    from engine.workspace import init_workspace

    chosen = workspace_from_env()
    root = Path(chosen).expanduser() if chosen else last_workspace() or default_workspace(Path.home())
    if not chosen:
        root = apply_agreed(root, Path.home())
    if not _is_workspace(root):
        if root.exists() and any(root.iterdir()):
            print(
                f"thimbleby: {root} already holds other files, so a workspace can't be made there. Move them, or start "
                "a workspace elsewhere with: thimbleby init <a new folder>",
                file=sys.stderr,
            )
            return 1
        init_workspace(root)
        print(f"Made your workspace in {root}.")
    return cmd_serve(_parser().parse_args(["serve", "-w", str(root), "--open"]))


def cmd_open(args: argparse.Namespace) -> int:
    """Open the workspace's app, which is already running, in the browser with the sign-in link, for a person whose
    browser lost its sign-in. It starts nothing."""
    ws = resolve(args.workspace)
    cfg = ws.config()
    prefix = "" if cfg.server.base_path == "/" else cfg.server.base_path
    from engine import launcher

    port = launcher.serving_port(ws.private_dir, cfg.server.port)
    url = f"{local_origin(cfg.server.host, port)}{prefix}/?token={ws.install_token()}"
    print(f"Open {url}")
    if not args.print_only:
        webbrowser.open(url)
    return 0


def make_app(
    ws: Workspace,
    cfg: Any,
    token: str,
    opened: Any,
    *,
    on_restart: Callable[[], None],
    on_erased: Callable[[list[str]], None],
    on_lost: Callable[[], None] | None = None,
    on_update: Callable[[str], None] | None = None,
) -> tuple[Any, Callable[[], None]]:
    """The running app for a workspace, and the function that gives back what it holds: its database opened, its lease
    taken and kept, its log attached. The app saves through that one opened database, so no write of its own passes by
    the hold on the workspace. The app calls that function when it shuts down, and before it deletes the workspace;
    calling it again does nothing. Shared by `thimbleby serve` and the desktop start (`engine/desktop.py`)."""
    from api.app import create_app
    from engine import app_log, run_record

    store = Store(ws.db_path, cfg=cfg)
    log_handler = app_log.install(ws, cfg, store)
    run_record.install_hooks()
    lease = Lease(store)
    app: Any = None
    released = False

    def let_go() -> None:
        nonlocal released
        if not released:
            released = True
            try:
                lease.release()
            finally:
                store.close()
                app_log.remove(log_handler)

    def shut_down() -> None:
        if not released:
            run_record.mark_quit(ws)
        let_go()

    def lost() -> None:
        """Another copy has the workspace: said where this copy was started, and on its open screen."""
        if on_lost is not None:
            on_lost()
        else:
            print("thimbleby: another copy took over this workspace.", file=sys.stderr)
        if app is not None:
            app.state.events.changed()

    try:
        earlier = lease.current()
        lease.acquire()
        lease.keep_alive(on_lost=lost)
        if note := untested_ai_note(ws, cfg, store):
            print(note, file=sys.stderr)
        try:
            app = create_app(
                ws,
                cfg,
                token,
                store=store,
                on_shutdown=shut_down,
                start_worker=True,
                on_restart=on_restart,
                sync_held=opened.action == "held",
                folder_unreadable=opened.problem if opened.held == "unreadable" else None,
                on_erased=on_erased,
                on_update=on_update,
            )
        finally:
            # Every start writes its line, one that fails too; then the mark that tells the next start how this one
            # ended.
            run_record.write_start_line(cfg, store)
    except BaseException:
        let_go()  # nothing runs here, so nothing here may go on holding the workspace
        raise
    run_record.mark_running(ws, earlier.heartbeat if earlier is not None else None)
    # No screen is open yet: what this start wrote itself is not a change the first press has to tell.
    app.state.events.opened()
    return app, shut_down


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    # A restore the person staged is swapped in before anything reads or opens the workspace, and before it is looked
    # for: a restore the computer stopped in the middle of may have its settings folder still to put in place.
    from engine import restore_in_app

    chosen = args.workspace or workspace_from_env()
    swapped, told = None, None
    if chosen:
        swapped, told = restore_in_app.swap_before_open(Workspace(Path(chosen).expanduser().resolve()))
    ws = resolve(args.workspace)
    from engine import app_update, update_flow

    # An update that failed after its version had opened the workspace needs the copy made before it back first.
    if app_update.restore_needed(ws) and (why := update_flow.put_back_work(ws)) is not None:
        print(f"thimbleby: {why} The workspace stays closed until it is. {WORK_NOT_BACK}", file=sys.stderr)
        return 1
    if told:
        if swapped == restore_in_app.RESTORED:
            print(f"Restored the workspace from the copy you chose. What was there before is kept in {told.kept}.")
        else:
            print(f"Note: {told.reason}", file=sys.stderr)
    flags = {
        "server.host": args.host,
        "server.port": args.port,
        "server.base_path": args.base_path,
        "server.open_browser": args.open_browser,
    }
    cfg = ws.config(flags=flags)
    if cfg.server.mode == "hosted":
        from engine import deploy_checks

        if failed := deploy_checks.run(ws, cfg):
            for line in failed:
                print(f"thimbleby: {line}", file=sys.stderr)
            return 1
        print("thimbleby: hosted mode isn't available yet; set server.mode to local.", file=sys.stderr)
        return 1
    if problem := local_address_problem(cfg.server):
        print(f"thimbleby: {problem}", file=sys.stderr)
        return 1
    from engine import launcher

    try:
        port = launcher.choose_port(cfg.server.port, cfg.server.port_tries)
    except launcher.PortsTaken as err:
        print(
            f"thimbleby: ports {err.first} to {err.last} are all in use. Stop the program using one, or choose "
            "another with --port.",
            file=sys.stderr,
        )
        return 1
    if port != cfg.server.port:
        print(f"Port {cfg.server.port} was in use, so Thimbleby is using port {port}.")
        flags["server.port"] = port
        cfg = ws.config(flags=flags)
    from engine.handover import Refused, open_or_hold

    try:
        opened = open_or_hold(ws, cfg)
    except Refused as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1
    remember_workspace(ws.root)
    if opened.kept:
        which, saved = opened.kept
        side = "this computer" if which == "here" else "the synced folder"
        print(f"Kept {side}'s copy. The other was saved to {saved}.")
    if opened.action == "loaded":
        print(f"Loaded the newer copy from the synced folder (this computer's copy was saved to {opened.backup}).")
    if opened.message:
        print(f"Note: {opened.message}", file=sys.stderr)
    if opened.conflict_copies:
        print(
            "Note: the synced folder has copies its sync service made on a conflict; they were not loaded:\n  "
            + "\n  ".join(opened.conflict_copies),
            file=sys.stderr,
        )
    for notice in (web_build_notice(repo_root()), temp_folder_notice(ws.root, system_temp_roots())):
        if notice:
            print(notice, file=sys.stderr)
    token = ws.new_install_token()  # new at each start; it opens a session and nothing else
    prefix = "" if cfg.server.base_path == "/" else cfg.server.base_path
    url = f"{local_origin(cfg.server.host, cfg.server.port)}{prefix}/?token={token}"
    print(f"Open {url}")
    if cfg.server.open_browser and not os.environ.pop(RESTARTED, ""):
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    restart = threading.Event()

    def ask_restart() -> None:
        restart.set()
        server.stop()

    gone: list[str] = []  # what a deletion of the workspace was to delete

    def stop_erased(paths: list[str]) -> None:
        gone.extend(paths)
        server.stop()

    from engine import app_log, run_record
    from engine.system_end import SystemEnd

    server: Any = None
    ended = threading.Event()

    def end() -> None:
        """The system asked for the end (a log-out, a closed terminal): stop as Ctrl+C does, and start nothing again."""
        ended.set()
        run_record.mark_ending(ws.private_dir)
        if server is not None:
            server.stop()

    # From before the running mark is written, so no ordinary end is taken for a crash.
    system_end = SystemEnd(end)
    try:
        run_record.install_hooks(app_log.log_path(ws).parent)
        app, shut_down = make_app(ws, cfg, token, opened, on_restart=ask_restart, on_erased=stop_erased)
    except BaseException:
        run_record.close_faults()
        system_end.close()
        raise
    config_current.warm(ws.config_dir)
    gc_policy.settle()

    class CockpitServer(uvicorn.Server):
        """The web server, with live streams ended first on the way out so it isn't kept waiting on them."""

        def handle_exit(self, sig: int, frame: Any) -> None:
            app.state.events.close()
            super().handle_exit(sig, frame)

        def stop(self) -> None:
            """Stop serving from any thread without a signal: a signal the server catches is raised again once it
            has stopped, which would end the process before it could start itself again."""
            app.state.events.close()
            self.should_exit = True

    # The server's own warnings and errors still show in the terminal, as they did, and reach the app's log too.
    terminal = logging.StreamHandler(sys.stderr)
    terminal.setLevel(logging.WARNING)
    logging.getLogger("uvicorn").addHandler(terminal)
    server = CockpitServer(
        uvicorn.Config(
            app,
            host=cfg.server.host,
            port=cfg.server.port,
            log_level="warning",
            # The server's own lines go through the app's logging, so its errors reach the app's log.
            log_config=None,
            timeout_keep_alive=KEEP_ALIVE,
            # A restart does not wait on a request that is stuck.
            timeout_graceful_shutdown=cfg.steward.restart_wait_seconds,
        )
    )
    if ended.is_set():  # asked for while the app was starting
        server.stop()
    try:
        server.run()
    except KeyboardInterrupt:
        restart.clear()
    finally:
        shut_down()
        run_record.close_faults()
        system_end.close()
    if gone:
        from engine import erase

        erase.sweep(ws.root, gone)
        return 0
    if restart.is_set() and not ended.is_set():
        return restart_self()
    return 0


#: Set in the environment of a process that started itself again, so it doesn't open another browser tab.
RESTARTED = "THIMBLEBY_RESTARTED"
#: Options that act once, at the start the person typed, never again on a restart: starting a sandbox over would erase
#: everything done in it since.
ONCE_ONLY = ("--fresh",)


def untested_ai_note(ws: Any, cfg: Any, store: Any) -> str | None:
    """A note for the terminal when an AI account exists and hasn't passed its test since its settings changed. A new
    workspace has no account yet, and its walkthrough adds and tests one, so it gets no note."""
    from engine.ai.smoke import ai_state, untested_since_change

    if not untested_since_change(ws, cfg) or ai_state(ws, cfg, store)[0] == "not_set_up":
        return None
    return (
        "Note: the AI account hasn't passed its test since its settings changed. Press Test on its screen, or run "
        "`thimbleby ai test`."
    )


def restart_args(args: list[str]) -> list[str]:
    """The command line to start again with: the same, without the options that act only once."""
    return [a for a in args if a not in ONCE_ONLY]


def restart_self() -> int:
    """Start this same command again to use new settings: the process replaces itself where the system allows it,
    and elsewhere (Windows) starts a new one and ends. If neither works, it says how to start it again."""
    command = [sys.executable, *restart_args(sys.orig_argv[1:])]
    os.environ[RESTARTED] = "1"  # the browser is already open on the app
    print("Restarting to use the new settings.", file=sys.stderr)
    sys.stderr.flush()
    sys.stdout.flush()
    try:
        if os.name == "nt":
            import subprocess

            subprocess.Popen(command)  # noqa: S603 - this same program again
            return 0
        os.execv(sys.executable, command)  # noqa: S606 - this same program again
    except OSError as err:
        shown = " ".join(restart_args(sys.orig_argv[1:])) or "thimbleby serve"
        print(f"thimbleby: couldn't restart by itself ({err}). Start it again with: {shown}", file=sys.stderr)
        return 1
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    ws = resolve(args.workspace)
    cfg = ws.config()
    store = Store(ws.db_path)
    try:
        files = export_data(store, ws.data_dir, with_secrets=args.with_secrets)
    finally:
        store.close()
    committed = False
    if cfg.storage.export.commit and not args.no_commit:
        committed = commit_export(ws.root, "Export", timeout=cfg.storage.export.git_timeout_seconds)
    print(f"Wrote {len(files)} files to {ws.data_dir}" + (" and committed them." if committed else "."))
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from engine import backup

    ws = resolve(args.workspace)
    # Loading records is hard to take back, so a backup comes first; without one nothing is loaded.
    backup.backup_before(ws, ws.config())
    store = Store(ws.db_path)
    try:
        source = args.data_dir or ws.data_dir
        if (source / ".cockpit").is_dir():
            from engine.sync import load_folder

            try:
                count = load_folder(store, source, ws.config())
            except (ValueError, OSError) as err:  # said in one line, as every refusal is
                raise StoreError(str(err)) from None
        else:
            count = import_data(store, source)
        left_out = values_left_out(store)
    finally:
        store.close()
    print(f"Loaded {count} records.")
    if left_out:
        print(
            "Left out of these files, where the app recognized them, and marked (passwords, codes, account numbers): "
            f"{left_out}."
        )
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    from engine.handover import Refused, keep

    ws = resolve(args.workspace)
    cfg = ws.config()
    if not cfg.storage.sync.folder.strip():
        print("thimbleby: no synced folder is set (storage.sync.folder).", file=sys.stderr)
        return 1
    try:
        saved = keep(ws, cfg, "here" if args.here else "folder")
    except Refused as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1
    print(f"Kept {'this computer' if args.here else 'the synced folder'}'s copy. The other was saved to {saved}.")
    return 0


def cmd_template(args: argparse.Namespace) -> int:
    from engine import templates

    if args.action == "list":
        for t in templates.shipped():
            print(f"{t['id']:<20} {t['name']}: {t['description']}")
        return 0
    ws = resolve(args.workspace)
    if not args.name:
        print("thimbleby: name the template (apply) or the file to write (save).", file=sys.stderr)
        return 1
    try:
        if args.action == "apply":
            plugins = templates.apply(ws, args.name)
            print(f"Applied {args.name}: set up {', '.join(plugins) or 'nothing'}. Restart the app to use it.")
        else:
            if not args.plugin:
                print("thimbleby: name the plugins whose settings to save with --plugin.", file=sys.stderr)
                return 1
            path = templates.save(ws, Path(args.name), args.title, args.description, args.plugin)
            print(f"Saved the template to {path}.")
    except templates.TemplateError as err:
        print(f"thimbleby: {err}", file=sys.stderr)
        return 1
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    ws = resolve(args.workspace)
    cfg = ws.config()
    width = max(len(path) for path, _, _ in cfg.flat())
    for path, value, layer in cfg.flat():
        print(f"{path:<{width}}  {value!r:<30}  ({layer})")
    return 0


def cmd_takeover(args: argparse.Namespace) -> int:
    ws = resolve(args.workspace)
    store = Store(ws.db_path)
    try:
        lease = Lease(store)
        held = lease.current()
        try:
            lease.acquire(force=args.force)
        except LeaseHeld as err:
            print(
                f"thimbleby: the copy on {err.info.host} still looks alive (last heartbeat {err.info.heartbeat}). "
                "Stop it, or run `thimbleby takeover --force` if you're sure it has stopped.",
                file=sys.stderr,
            )
            return 1
        lease.release()
    finally:
        store.close()
    print("This workspace is free to open here." if held else "Nobody was holding this workspace.")
    return 0


def cmd_ai(args: argparse.Namespace) -> int:
    from engine.ai.checked import remember
    from engine.ai.smoke import lift_pauses, record, smoke_test, tier_summary
    from engine.ai.spending import BudgetReached
    from engine.worker import release_account

    ws = resolve(args.workspace)
    cfg = ws.config()
    store = Store(ws.db_path)
    try:
        results = smoke_test(cfg, os.environ, store=store)
    except BudgetReached as err:
        print(err)  # the spending limits have no room for the check's calls: nothing was sent
        return 1
    finally:
        store.close()
    for r in results:
        role = "main" if r.main else "fallback"
        print(f"{'ok  ' if r.ok else 'FAIL'}  {r.tier:<10} {role:<8} {r.account or '-'}: {r.detail}")
        if r.key_source:
            print(f"      ({r.key_source})")
    record(ws, results, cfg)
    remember(ws, cfg, results)
    if freed := lift_pauses(ws, results):
        store = Store(ws.db_path)
        try:
            release_account(store, freed)  # the work that waited on an account that answers again goes on
        finally:
            store.close()
    lines, every = tier_summary(results)
    print("\n".join(lines))
    return 0 if every else 1


def cmd_backup(args: argparse.Namespace) -> int:
    from engine.backup import run_backup, state

    ws = resolve(args.workspace)
    cfg = ws.config()
    if not cfg.storage.backups.targets:
        print("thimbleby: no backup folder is set; add one under storage.backups.targets.", file=sys.stderr)
        return 1
    kept = run_backup(ws, cfg)  # it also holds the day backups were first looked after, and this computer's own copy
    status = {t.path: kept[t.path] for t in cfg.storage.backups.targets}
    for path, result in status.items():
        print(
            f"{result.get('label') or path}: " + (f"failed: {result['last_error']}" if result["last_error"] else "ok")
        )
    print(state(ws, cfg).message)
    return 1 if any(r["last_error"] for r in status.values()) else 0


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 100_000 else f"{size / 1000:.0f} KB"


def cmd_erase(args: argparse.Namespace) -> int:
    from engine import erase

    ws = resolve(args.workspace)
    cfg = ws.config()
    store = Store(ws.db_path, cfg=cfg)
    lease = Lease(store)
    try:
        lease.acquire()  # refuses while the app is running on this workspace
        found = erase.plan(ws, cfg)
        print(f"This deletes the workspace {found.name} for good, and everything the app kept of it:")
        for item in found.items:
            how = {
                erase.BACKUP: "a backup copy",
                erase.UNFINISHED: "a backup copy that was never finished",
            }.get(item.kind, "in the workspace folder")
            more = f", {item.commits} changes in its history" if item.commits else ""
            if item.elsewhere:
                more += "; made while this workspace was at another place"
            print(f"  {item.path}  ({how}; {item.files} files, {_megabytes(item.bytes)}{more})")
        for item in found.stays:
            if item.kind == erase.SYNCED:
                print(f"Not deleted: {item.path} is shared with another computer. Delete its files there yourself.")
            elif item.kind == erase.AWAY:
                print(
                    f"Not deleted: {item.path} can't be opened now, so backup copies may stay in it. Connect it and "
                    "run this again, or delete them there yourself."
                )
            elif item.kind == erase.EARLIER:
                print(f"Not deleted: {item.path} still holds backup copies made earlier. Delete them there yourself.")
            elif item.kind == erase.UNOWNED:
                print(
                    f"Not deleted: {item.path} is a backup copy that doesn't say which workspace it is of. Delete it "
                    "yourself if it is this one's."
                )
            elif item.kind == erase.LEFT:
                print(
                    f"Not deleted: {item.path} was set aside when it couldn't be opened. Delete that folder yourself "
                    "when you don't need it."
                )
            else:
                print(
                    f"Not deleted: {item.path}. This workspace was opened from a backup, and this copy may belong to "
                    "the workspace it came from."
                )
        print("Deleting one item in the app keeps its history; this removes the history too. It can't be undone.")
        typed = args.confirm
        if typed is None and sys.stdin.isatty():
            typed = input(f"Type {found.name} to delete all of it: ").strip()
        if typed != found.name:
            print(f"thimbleby: nothing was deleted. Run it again with --confirm {found.name} to delete all of it.")
            return 2
        result = erase.erase(ws, cfg, found.token, before=store.close)
    finally:
        if ws.db_path.exists():
            with contextlib.suppress(Exception):
                lease.release()
        store.close()
    for path, why in result.failed:
        print(f"thimbleby: couldn't delete {path}: {why}", file=sys.stderr)
    print(f"Deleted {len(result.removed)} places." + (" Some stayed; see above." if result.failed else ""))
    return 1 if result.failed else 0


def _eval_progress(result, done: int, total: int) -> None:
    """One line per finished case on stderr, so a long run shows it is moving; the report itself goes to stdout."""
    outcome = "not run" if result.not_run else "passed" if result.passed else "failed"
    print(f"[{done}/{total}] {result.case}: {outcome} ({result.seconds:.0f}s)", file=sys.stderr, flush=True)


FAILURE_PART_LIMIT = 300
FAILURE_PARTS = ("missing", "forbidden", "extra", "error", "kept", "given")


def _failed(result: Any) -> bool:
    """Whether a run failed: it ran, and it did not pass."""
    return not result.passed and not result.not_run


def _failure_line(result: Any) -> str:
    """One compact line for a failing run: the non-empty parts of what went wrong, each cut to a fixed length."""
    parts = []
    for name in FAILURE_PARTS:
        value = getattr(result, name)
        if not value:
            continue
        text = f"{name}: " + (value if isinstance(value, str) else "; ".join(value))
        parts.append(text if len(text) <= FAILURE_PART_LIMIT else text[: FAILURE_PART_LIMIT - 1] + "…")
    return f"FAILED {result.case} run {result.run}: " + " | ".join(parts)


def _failed_cases_of(report_file: Path) -> tuple[list[str], str]:
    """The case ids with at least one failing run in a saved report, and the reason when there are none."""
    try:
        rows = json.loads(report_file.read_text(encoding="utf-8"))["results"]
        failed = [r["case"] for r in rows if not r["passed"] and not r.get("not_run")]
    except (OSError, ValueError, KeyError, TypeError):
        return [], f"thimbleby: {report_file} is missing or is not a report written by --out."
    if not failed:
        return [], f"thimbleby: no case failed in {report_file}, so there is nothing to run again."
    return list(dict.fromkeys(failed)), ""


def _keep_in_matrix(workspace: Path, report: Any) -> None:
    """Add the report's runs to the workspace's capability matrix (design 6.16); a matrix that can't be written is said,
    never a reason to lose the report."""
    from engine.ai.matrix import record_report
    from engine.config import ConfigError, load_config
    from engine.workspace import Workspace

    try:
        days = load_config(workspace / "config", env={}).ai.skills.stale_days
        record_report(Workspace(workspace), report, stale_days=days)
    except (ConfigError, OSError) as err:
        print(f"thimbleby: the results were not added to what each model can do: {err}", file=sys.stderr, flush=True)


def _evaluation_meter(workspace: Path) -> tuple[Any, Any]:
    """The workspace's store and the meter that counts an evaluation's calls in it. Neither for a folder that has no
    database (a template), which has no spending to count in."""
    from engine.ai.measure import Meter, settings_now
    from engine.config import load_config
    from engine.storage import Store
    from engine.workspace import Workspace

    ws = Workspace(workspace)
    if not ws.db_path.is_file():
        return None, None
    store = Store(ws.db_path)
    env = dict(os.environ)
    return store, Meter(store, load_config(ws.config_dir, env=env), settings=settings_now(ws, env))


def cmd_evaluate(args: argparse.Namespace) -> int:
    from engine.config import load_config
    from engine.evaluate import Report, evaluate
    from engine.pairs import evaluate_pairs
    from engine.replays import evaluate_replays

    if args.pairs and args.replays:
        print("thimbleby: choose --pairs or --replays, not both.", file=sys.stderr)
        return 1
    if args.case_failed:
        failed_cases, reason = _failed_cases_of(args.case_failed.expanduser())
        if reason:
            print(reason, file=sys.stderr)
            return 1
        args.only = list(dict.fromkeys([*(args.only or []), *failed_cases]))
    workspace = args.workspace.expanduser() if args.workspace else None
    if workspace is not None and not workspace.is_dir():
        print(
            f"thimbleby: there is no workspace at {workspace}. Give -w the folder thimbleby init made.", file=sys.stderr
        )
        return 1
    template = args.template or workspace
    if template is None:
        print(
            "thimbleby: say which cases to run: --workspace <your workspace> or --from <a workspace>.", file=sys.stderr
        )
        return 1
    folder = "pairs" if args.pairs else "replays" if args.replays else "evals"
    if not (template / folder).is_dir():
        print(
            f"thimbleby: {template} has no {folder}/ folder. Add --from with a workspace that has one, "
            "for example the test data's tests/workspaces/made-up-b in the repository.",
            file=sys.stderr,
        )
        return 1
    if workspace is not None and not args.ai_config:
        args.ai_config = workspace / "config" / "ai.yaml"
    if args.ai_config and not Path(args.ai_config).is_file():
        print(
            f"thimbleby: {args.ai_config} isn't there, so there is no AI setup to run the cases with.", file=sys.stderr
        )
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        config_dir = template / "config"
        if args.ai_config:
            config_dir = Path(tmp)
            shutil.copyfile(args.ai_config, config_dir / "ai.yaml")
        settings = load_config(config_dir, env={}).ai.evaluation
    # A plugin's own cases come with the golden set; the learning pairs and the replays are the core's.
    how = {} if args.pairs or args.replays else {"packs_of": workspace}
    out = args.out.expanduser() if args.out else None
    runs = args.runs or settings.runs
    done: list[Any] = []

    def progress(result: Any, n: int, total: int) -> None:
        _eval_progress(result, n, total)
        if out is not None:
            done.append(result)
            write_whole(out, Report(args.account or "configured", runs, done).as_json())

    run_set = evaluate_pairs if args.pairs else evaluate_replays if args.replays else evaluate
    # With the person's own workspace, what the cases cost counts there, toward its limits, as the app's tests do.
    store, meter = _evaluation_meter(workspace) if workspace is not None and not args.stub else (None, None)
    try:
        report = run_set(
            template,
            account=args.account,
            runs=runs,
            stub=args.stub,
            only=args.only,
            ai_config=args.ai_config,
            **how,
            progress=progress,
            notice=lambda line: print(line, file=sys.stderr, flush=True),
            meter=meter,
        )
    finally:
        if meter is not None:
            meter.release()
        if store is not None:
            store.close()
    if meter is not None and meter.reason is not None:
        from engine.ai.measure import limit_words

        print(limit_words(load_config(workspace / "config", env=dict(os.environ)), meter.reason), file=sys.stderr)
    if out is not None:
        write_whole(out, report.as_json())
        print(f"The report is in {out}.", file=sys.stderr, flush=True)
    if workspace is not None:
        _keep_in_matrix(workspace, report)
    print(report.as_json() if args.json else report.text(), flush=True)
    lines = [_failure_line(r) for r in report.results if _failed(r)]
    if not lines:
        print("No run failed.", file=sys.stderr, flush=True)
    else:
        for line in lines:
            print(line, file=sys.stderr, flush=True)
        if out is not None:
            failures = out.with_name(out.name + ".failures.txt")
            write_whole(failures, "\n".join(lines) + "\n")
            print(f"The failures are in {failures}.", file=sys.stderr, flush=True)
    return 0 if report.pass_rate() >= settings.min_score else 1


def cmd_selfcheck(args: argparse.Namespace) -> int:
    from engine.selfcheck import run

    return run(private_workspace=Path(args.workspace) if args.workspace else None)


if __name__ == "__main__":
    raise SystemExit(main())
