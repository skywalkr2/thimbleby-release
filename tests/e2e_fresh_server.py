"""Starts the app for the journey tests the way a person does: `cockpit init` with no template, then `cockpit serve`.

    uv run python -m tests.e2e_fresh_server --port 8783 --state /path/to/state [--https-port 8791] [--mail] [--add-ons]

This script only prepares what the person's computer would already have, then replaces itself with the real serve
command, so the journeys run the real start-up (including Restart now, which needs the process `cockpit serve` started):

- a new workspace made by `cockpit init` with no template, no account and nothing set;
- a folder for backups that exists (the person picks it on screen) and a folder to read as a source;
- the file `info.json` in the state folder, which the fake services (`tests.fake_services`) serve to the browser tests:
  the app's token, those two folders and the workspace.

With `--https-port` the fake services also answer over HTTPS. The app is made to trust their throwaway authority the
standard way, through `SSL_CERT_FILE` in its environment; nothing in the app changes for it.

- `--mail` turns on a mail and calendar add-on, as an add-on the person had already installed and turned on would be.
- `--add-ons` points the Add-ons screen at the fake catalog (and away from the one the app came with), and runs the app
  in a throwaway virtual environment that sees the project's packages, so an install from the screen goes into the
  throwaway one and never into the project's own.
- `--catalog-by-environment` (with `--add-ons`) names the fake catalog through the app's environment settings and
  leaves the workspace's settings files exactly as `cockpit init` wrote them.
- The app is always served through `tests.e2e_serve`, the same serve command with its one test-only route beside the app
  (moving the watcher's reads back in time), and with the token above as its install token and as a session value, so
  the browser tests' helpers can send it as the bearer. `--test-routes` is kept for the callers that pass it.
- `--stand-in-mailbox` answers every sign-in to a mail server with an in-memory mailbox, so a mailbox added with an app
  password is really added and no mail service is ever reached.
- `--log` keeps what the app prints in `app.log` in the state folder (named in `info.json`) and names the app's own log
  file (`app_log`), so a test can count the restarts the app made from the second.

Nothing else is set in the workspace's settings; the developer switch for the wording check is the only other thing
added to the environment, as in every test.
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

from engine import app_log
from engine.addons import ENV_ADDONS_DIR, SITE, default_folder
from engine.cli import add_plugin
from engine.cli import main as cockpit
from engine.config.yaml_edit import set_key
from engine.workspace import Workspace
from tests.e2e_home import use_home
from tests.platforms import WINDOWS

# The browser tests run with the wording check on, so a message that names a file, a key or a command fails there too.
os.environ["COCKPIT_CHECK_WORDING"] = "1"

PLUGINS = Path(__file__).parent / "fixtures" / "plugins"
LOOPBACK = "127.0.0.1"


def prepare(state: Path) -> Workspace:
    """A clean state folder holding the workspace `cockpit init` makes, and the two folders the journeys use."""
    shutil.rmtree(state, ignore_errors=True)
    state.mkdir(parents=True)
    # `home` is the app's home folder, where the folder chooser starts: it holds the backup folder, not the workspace.
    (state / "home" / "offsite").mkdir(parents=True)
    (state / "source").mkdir()
    # From here on the app and all it starts see that home and never this computer's, on every system.
    use_home(state / "home")
    path = state / "workspace"
    if cockpit(["init", str(path)]) != 0:
        raise SystemExit("cockpit init failed")
    return Workspace(path)


def trust_services(state: Path, https_port: int) -> str:
    """Make the app trust the fake services' authority the standard way and tell the mail add-on where its service is.
    The authority's file is written by the fake services when they start, after this script; it is read when needed.
    Local addresses are never sent through a proxy. Returns the services' address."""
    address = f"https://{LOOPBACK}:{https_port}"
    os.environ["SSL_CERT_FILE"] = str(state / "tls" / "authority.pem")
    os.environ.pop("SSL_CERT_DIR", None)
    os.environ["JOURNEY_SERVICE_ADDRESS"] = address
    for name in ("NO_PROXY", "no_proxy"):
        hosts = [h for h in os.environ.get(name, "").split(",") if h]
        if LOOPBACK not in hosts:
            os.environ[name] = ",".join([*hosts, LOOPBACK])
    return address


def use_catalog(ws: Workspace, address: str) -> None:
    """The workspace's catalog setting names the fake feed and not the one the app came with."""
    path = ws.config_dir / "workspace.yaml"
    text = set_key(path.read_text(encoding="utf-8"), ["plugins", "catalog", "feeds"], [f"{address}/catalog/packs.yaml"])
    text = set_key(text, ["plugins", "catalog", "own_feeds"], [f"{address}/catalog/packs.yaml"])
    text = set_key(text, ["plugins", "catalog", "shipped_feed"], False)
    path.write_text(text, encoding="utf-8")


def use_catalog_by_environment(address: str) -> None:
    """The same, through the app's environment settings; no settings file is touched."""
    os.environ["COCKPIT__WORKSPACE__PLUGINS__CATALOG__FEEDS"] = json.dumps([f"{address}/catalog/packs.yaml"])
    os.environ["COCKPIT__WORKSPACE__PLUGINS__CATALOG__OWN_FEEDS"] = json.dumps([f"{address}/catalog/packs.yaml"])
    os.environ["COCKPIT__WORKSPACE__PLUGINS__CATALOG__SHIPPED_FEED"] = "false"


def throwaway_python(state: Path) -> tuple[Path, Path]:
    """A virtual environment in the state folder that sees the project's packages (a `.pth` file lists the project's
    own search path), so packs installed from the screen land in this one. Returns its interpreter and the project's
    folder for installed packages, which an install must never touch."""
    venv = state / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)  # noqa: S603
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    own = json.loads(
        subprocess.run(
            [python, "-c", "import json,sys;print(json.dumps(sys.path))"], capture_output=True, text=True, check=True
        ).stdout  # noqa: S603
    )
    site = Path(
        subprocess.run(
            [python, "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )  # noqa: S603
    project = [p for p in sys.path if p and p not in own and Path(p).is_dir()]
    (site / "project.pth").write_text("\n".join(project) + "\n", encoding="utf-8")
    return python, Path(sysconfig.get_paths()["purelib"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--https-port", type=int, default=0)
    parser.add_argument("--mail", action="store_true")
    parser.add_argument("--add-ons", action="store_true")
    parser.add_argument(
        "--small-pages",
        action="store_true",
        help="the full read asks in pages of 40 messages, so a read of a real-sized mailbox has several pages",
    )
    parser.add_argument("--catalog-by-environment", action="store_true")
    parser.add_argument("--log", action="store_true")
    parser.add_argument("--test-routes", action="store_true")
    parser.add_argument(
        "--agent",
        action="store_true",
        help="a stand-in command-line agent program the person can name as their AI account "
        "(`info.json` has its path as `agent_command`)",
    )
    parser.add_argument(
        "--no-sent-mail", action="store_true", help="the mail add-on names no sent mail (it does by default)"
    )
    parser.add_argument(
        "--stand-in-mailbox", action="store_true", help="every mail server the app signs in to is an in-memory one"
    )
    args = parser.parse_args()
    state = args.state.resolve()
    # Add-ons this test app installs go to its own folder, never the computer's real add-ons folder.
    os.environ[ENV_ADDONS_DIR] = str(state / "addons")
    ws = prepare(state)
    info = {
        "token": "e2e-token",
        "workspace": str(ws.root),
        # The app's home folder is `home` in the state folder, so the folder chooser starts there and the person picks
        # `offsite` from its list: the way to a folder is never typed.
        "home": str(state / "home"),
        "backup_folder": str(state / "home" / "offsite"),
        "source_folder": str(state / "source"),
    }
    python = Path(sys.executable)
    if args.no_sent_mail:
        os.environ["JOURNEY_SENT_MAIL"] = "0"
    if args.stand_in_mailbox:
        os.environ["E2E_STAND_IN_MAILBOX"] = "1"
    if args.small_pages:
        os.environ["COCKPIT__WATCH__FULL_READ_PAGE_ITEMS"] = "40"
    if args.https_port:
        address = trust_services(state, args.https_port)
        if args.add_ons:
            (use_catalog_by_environment(address) if args.catalog_by_environment else use_catalog(ws, address))
    if args.mail:
        add_plugin(ws, str(PLUGINS / "journey_mail"))
    if args.add_ons:
        python, project_site = throwaway_python(state)
        info["project_site"] = str(project_site)
        info["install_target"] = str(state / "addons" / SITE)
        # The app's own data place in its home folder, which the journeys check stays untouched.
        info["real_install_target"] = str(default_folder() / SITE)
    if args.agent:
        # A program the person names by its path: it starts the stand-in agent with the interpreter the tests run on.
        program = state / "agent" / "stand-in-agent"
        program.parent.mkdir()
        program.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).parent / "fake_agent.py"}" "$@"\n', encoding="utf-8"
        )
        program.chmod(0o755)
        info["agent_command"] = str(program)
    if args.log:
        info["log"] = str(state / "app.log")
        # The app's own log file holds its warnings once it runs (the root logger has a handler then, so nothing reaches
        # the standard error stream); the restarts are counted from it.
        info["app_log"] = str(app_log.log_path(ws))
    (state / "info.json").write_text(json.dumps(info), encoding="utf-8")
    if args.log:
        # What the app prints goes to the file, through the serve command that replaces this process.
        with open(info["log"], "ab") as log:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
    # Always through the test serve command: it pins this token as the app's install token and as a session value.
    os.environ["E2E_INSTALL_TOKEN"] = info["token"]
    module = "tests.e2e_serve"
    command = [str(python), "-m", module, "serve", "-w", str(ws.root), "--port", str(args.port), "--no-open"]
    sys.stdout.flush()
    sys.stderr.flush()
    if WINDOWS and python == Path(sys.executable):
        # A program there can't take over a process: the one that started it would see it end. So the command runs here.
        sys.argv = [module, *command[3:]]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
        return
    os.execv(command[0], command)  # noqa: S606 - the real serve command takes over this process


if __name__ == "__main__":
    main()
