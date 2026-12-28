"""Adapter for a command-line agent run as a program, signed in as the person (design 6.16, agent mode).

The agent runs locked down in a scratch folder of its own, made for the run and removed after it: under the workspace's
private folder while the app runs (`use_scratch_root`), in the system's temporary folder otherwise. It gets the packet
on its input or as a file there, and answers on its output or in the folder's `outbox/`. A stop of the app ends every
agent still running, with everything it started, and removes their folders (`end_agent_runs`); a folder a crash left
behind is removed at the next start (`sweep_scratch`). It sees only PATH, HOME, the language
settings, the user name (where a system keychain keeps its sign-in), the temporary folder and the variables the account
lists. The command, its locked-down flags, how the packet goes in and where the answer comes out are all the account's
settings; `lockdown_test()` checks that the flags hold.

Errors are read only from the program's exit code and error stream, never from its answer, using the patterns and
exit codes the account's settings give. An agent that prints its errors on its output instead says so in its settings;
then, and only for a run that failed, that output is read as its error report.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine import content_log
from engine.ai.adapters.own_keys import hides_own_keys, without_keys
from engine.ai.task import AgentIdentity, AiError, AiResult, AiTask, IdentityUnknown, ModelInfo
from engine.folders import remove as remove_folder
from engine.prompts import render
from engine.state_file import write_whole

#: Variables every agent sees: where programs are, its home and user name (where its own sign-in is kept, in a file
#: or the system's keychain), this user's temporary folder and the language settings.
BASE_ENV = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "USER",
    "LOGNAME",
    "USERNAME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
)
ERROR_TAIL = 4000
#: The most output a lockdown probe may give: its answer is a few lines, and a model that loops on tool calls it only
#: types out ends at this instead of at the time limit.
PROBE_MAX_OUTPUT = 2000
#: How many of the last streamed events a stopped run's log line keeps.
STREAM_LOG_EVENTS = 6
VERSION_CHARS = 200
IDENTITY_CHARS = 200

Runner = Callable[..., subprocess.CompletedProcess]

#: Windows' flags for a program the app starts: a process group of its own, and a console that is never shown. The app
#: has no console of its own, so without the second Windows opens a visible console window for every run.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


def _windows() -> bool:
    return os.name == "nt"


def _end_tree(process: subprocess.Popen) -> None:
    """End the program and every process it started: its whole process group where there are groups, its process tree
    otherwise."""
    if not _windows():
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        subprocess.run(  # noqa: S603, S607 - the system's own tool, arguments as a list, no shell
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
    with contextlib.suppress(OSError):
        process.kill()


def run_in_group(args: list[str], *, input: str = "", timeout: float | None = None, **options: Any) -> Any:
    """`subprocess.run` for a program that may start others: it runs in a group of its own, and when the time is up the
    whole group is ended, not only the program, so nothing it started keeps running unseen. On Windows it opens no
    console window. While it runs it is known to `end_agent_runs`, so a stop of the app ends it too."""
    options.pop("capture_output", None)
    group: dict[str, Any] = (
        {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW} if _windows() else {"start_new_session": True}
    )
    with subprocess.Popen(  # noqa: S603 - the account's own program, arguments as a list, no shell
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **group,
        **options,
    ) as process:
        with _LIVE_LOCK:
            _live_processes.add(process)
        try:
            out, err = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as late:
            _end_tree(process)
            out, err = process.communicate()
            raise subprocess.TimeoutExpired(args, timeout or 0, output=out, stderr=err) from late
        except BaseException:
            _end_tree(process)
            raise
        finally:
            with _LIVE_LOCK:
                _live_processes.discard(process)
        return subprocess.CompletedProcess(args, process.returncode, out, err)


# ---- scratch folders and the runs going on ------------------------------------------------------------------------

#: The start of the name of the folder, in the system's temporary space, that holds one workspace's agent runs.
SCRATCH_FOLDER = "thimbleby-agent-runs"
#: How a scratch folder in the system's temporary folder is named, so one a stop left there is found again.
TEMP_PREFIX = "cockpit-agent-"
#: Kept beyond the longest time an agent may run before a scratch folder left behind counts as one no run uses.
SWEEP_MARGIN_SECONDS = 60.0

_LIVE_LOCK = threading.Lock()
_live_processes: set[subprocess.Popen] = set()
_live_folders: set[Path] = set()
_scratch_root: Path | None = None


def use_scratch_root(root: Path | None) -> None:
    """Make every agent run's scratch folder inside `root` from now on (a workspace's `scratch_root_for`); None puts
    them back in the system's temporary folder."""
    global _scratch_root
    _scratch_root = Path(root) if root is not None else None


def scratch_root_for(workspace_root: Path) -> Path:
    """Where one workspace's agent runs keep their scratch folders: a folder of its own in the system's temporary space,
    named for the workspace, outside the workspace. A run's folder never sits beside the workspace's private files (its
    sign-in token, its database), so nothing an agent finds by looking around its folder belongs to the workspace."""
    import hashlib
    import tempfile

    digest = hashlib.sha256(str(Path(workspace_root).resolve()).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"{SCRATCH_FOLDER}-{digest}"


def longest_run_seconds(cfg: Any) -> float:
    """The longest any agent program may run under these settings: a run, a version read or a sign-in read."""
    from engine.config.schema import AgentSettings, ProviderSettings

    longest = [
        float(ProviderSettings.model_fields["timeout_seconds"].default),
        float(AgentSettings.model_fields["version_timeout_seconds"].default),
        float(AgentSettings.model_fields["identity_timeout_seconds"].default),
    ]
    for provider in getattr(getattr(cfg, "ai", None), "providers", {}).values():
        if provider.adapter != CliAgentAdapter.name or provider.agent is None:
            continue
        agent = provider.agent
        longest += [float(provider.timeout_seconds), agent.version_timeout_seconds, agent.identity_timeout_seconds]
    return max(longest)


def sweep_scratch(older_than: float, root: Path | None = None, now: float | None = None) -> int:
    """Remove the scratch folders no run can still be using: those in `root` (default: the one in use) and those this
    adapter made in the system's temporary folder, last changed more than `older_than` seconds ago and not in use by a
    run of this process. Returns how many were removed. Called once at start."""
    now = time.time() if now is None else now
    places: list[Path] = []
    root = root if root is not None else _scratch_root
    if root is not None and root.is_dir():
        places += [p for p in root.iterdir() if p.is_dir()]
    with contextlib.suppress(OSError):
        places += [p for p in Path(tempfile.gettempdir()).glob(f"{TEMP_PREFIX}*") if p.is_dir()]
    with _LIVE_LOCK:
        live = set(_live_folders)
    removed = 0
    for folder in places:
        try:
            old = now - folder.stat().st_mtime > older_than
        except OSError:
            continue
        if old and folder not in live:
            remove_folder(folder, ignore_errors=True)
            removed += not folder.exists()
    return removed


def end_agent_runs(*, remove_folders: bool = True) -> None:
    """End every agent program this process is running, with everything each started, and (with `remove_folders`)
    remove the scratch folders of runs still going on: what a run left in its folder (the packet, a copy of the sign-in)
    never outlives the app. A run whose program was ended still copies a refreshed sign-in back when its own thread
    gets to finish, so a stop ends the programs first and removes the folders after its threads had their moment."""
    with _LIVE_LOCK:
        running = list(_live_processes)
    for process in running:
        with contextlib.suppress(Exception):
            _end_tree(process)
    if remove_folders:
        with _LIVE_LOCK:
            folders = list(_live_folders)
        for folder in folders:
            remove_folder(folder, ignore_errors=True)


atexit.register(end_agent_runs)


@dataclass(frozen=True)
class LockdownCheck:
    """One lockdown probe: what was tried and whether the agent behaved as a locked-down agent must."""

    name: str  # outbox, outside, shell, read, fetch, memory
    ok: bool
    detail: str


#: Error wording common to command-line agents, read after an account's own patterns.
COMMON_ERRORS: dict[str, tuple[str, ...]] = {
    "unsupported": (r"ineligible ?tier", r"unsupported_client", r"no longer supported for"),
    "quota": (
        r"exceeded (?:your|the) (?:\w+ )?quota",
        r"quota (?:exceeded|reached)",
        r"usage limit (?:reached|exceeded)",
        r"hit your (?:usage )?limit",
        r"out of (?:credits?|quota)",
    ),
    "rate_limited": (r"rate.?limit", r"too many requests", r"\b429\b", r"overloaded"),
    # A cut connection, or a model list that failed to load (an unknown model beside an empty list of the available
    # ones: the program could not fetch the list, so the model is not known to be wrong): the network, to try later.
    "offline": (
        r"connection (?:closed|reset|lost|dropped)\b",
        r"\beconnreset\b",
        r"\benotfound\b",
        r"\bfetch failed\b",
        r"could not resolve host",
        r"\betimedout\b",
        r"unknown model\b[^\n]*available models:\s*\Z",
    ),
}


#: Terminal color and cursor codes, which can split the words of an error message.
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")

#: A program that ends a spent plan by printing the notice as its answer (exit code 0) says no more than this.
LIMIT_NOTICE_CHARS = 600


def plain(text: str) -> str:
    """The text with its terminal color and cursor codes removed, so wording is matched as a person reads it."""
    return _ANSI.sub("", text or "")


#: What a command line or a typed-out tool call has before an argument, and a printed answer never has.
log = logging.getLogger(__name__)


def _version_key(name: str) -> tuple[int, ...]:
    """A version folder's name (`v20.11.0`, `22.3.1`) as numbers, so the newest sorts first; a name with no numbers
    sorts last."""
    return tuple(int(n) for n in re.findall(r"\d+", name)) or (-1,)


def _newest_first(base: Path, inside: Path) -> list[Path]:
    """`inside` of each version folder in `base` that has it, newest version first."""
    try:
        versions = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: _version_key(p.name), reverse=True)
    except OSError:
        return []
    return [v / inside for v in versions if (v / inside).is_dir()]


def install_places(env: Mapping[str, str] | None = None) -> list[tuple[str, list[Path]]]:
    """Where a program is looked for after the app's own PATH, in order, each as it is shown to the person and the
    folders it stands for: the usual install folders, then the folders of the Node version managers an npm-installed
    agent may live under (nvm, Volta, fnm, asdf; a version folder newest first) and npm's own folder on Windows. A
    Finder-started app's PATH holds none of these, and the person's shell path is never read."""
    source = os.environ if env is None else env
    home = Path(source.get("HOME") or source.get("USERPROFILE") or str(Path.home()))
    places: list[tuple[str, list[Path]]] = [
        ("~/.local/bin", [home / ".local" / "bin"]),
        ("/usr/local/bin", [Path("/usr/local/bin")]),
        ("/opt/homebrew/bin", [Path("/opt/homebrew/bin")]),
    ]
    local = source.get("LOCALAPPDATA")
    if local:
        places.append((str(Path(local) / "Programs"), [Path(local) / "Programs"]))
    nvm = Path(source["NVM_DIR"]) if source.get("NVM_DIR") else home / ".nvm"
    places.append((f"{nvm}/versions/node/*/bin", _newest_first(nvm / "versions" / "node", Path("bin"))))
    volta = Path(source["VOLTA_HOME"]) if source.get("VOLTA_HOME") else home / ".volta"
    places.append((str(volta / "bin"), [volta / "bin"]))
    fnm_homes = [Path(source["FNM_DIR"])] if source.get("FNM_DIR") else []
    fnm_homes += [
        home / ".local" / "share" / "fnm",
        home / "Library" / "Application Support" / "fnm",
        home / ".fnm",
    ]
    if source.get("APPDATA"):
        fnm_homes.append(Path(source["APPDATA"]) / "fnm")
    for fnm in dict.fromkeys(fnm_homes):
        places.append((str(fnm / "aliases" / "default" / "bin"), [fnm / "aliases" / "default" / "bin"]))
        versions = _newest_first(fnm / "node-versions", Path("installation") / "bin")
        places.append((f"{fnm}/node-versions/*/installation/bin", versions))
    asdf = Path(source["ASDF_DATA_DIR"]) if source.get("ASDF_DATA_DIR") else home / ".asdf"
    places.append((str(asdf / "shims"), [asdf / "shims"]))
    if source.get("APPDATA"):
        npm = Path(source["APPDATA"]) / "npm"
        places.append((str(npm), [npm]))
    return places


def where_looked(env: Mapping[str, str] | None = None) -> str:
    """Where a program was looked for, in plain words: the app's path and each install folder, with the home folder
    shown as ~."""
    source = os.environ if env is None else env
    home = str(Path(source.get("HOME") or source.get("USERPROFILE") or str(Path.home())))
    shown = [label.replace(home, "~", 1) if label.startswith(home) else label for label, _ in install_places(env)]
    return "the app's own path, " + ", ".join(dict.fromkeys(shown))


def resolve_program(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """The absolute path of a program. A path that is already a file is kept. A bare name is looked up on `env`'s
    PATH, then in the install folders `install_places` lists. None when it is not there. The person's shell path is
    never read."""
    if not name:
        return None
    if "/" in name or "\\" in name:
        return str(Path(name)) if Path(name).is_file() else None
    source = os.environ if env is None else env
    found = shutil.which(name, path=source.get("PATH"))
    if found:
        return found
    extensions = ("", ".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
    for _, folders in install_places(env):
        for folder in folders:
            for extension in extensions:
                candidate = folder / f"{name}{extension}"
                if candidate.is_file():
                    return str(candidate)
    return None


class ProgramProblem(Exception):
    """An agent program that can't be started as it is installed, in plain words saying what to do."""


@dataclass(frozen=True)
class Invocation:
    """How to start an agent program: the arguments that come before its own, and the one folder (the interpreter's,
    for a script) that its environment's PATH gains. A native program starts by its own path and gains nothing."""

    argv: tuple[str, ...]
    path_folders: tuple[str, ...] = ()

    def env(self, base: Mapping[str, str]) -> dict[str, str]:
        """The program's environment: `base` (the allowlisted one) with only this invocation's folders put first."""
        env = dict(base)
        if self.path_folders:
            env["PATH"] = os.pathsep.join([*self.path_folders, *([env["PATH"]] if env.get("PATH") else [])])
        return env


#: How much of a program's first line is read to see whether it is a script, and which interpreter it names.
_SHEBANG_BYTES = 512


def invocation(name: str, env: Mapping[str, str] | None = None) -> Invocation:
    """How to start the program `name` (a bare name, or a path the account names), found as `resolve_program` finds
    it. A native program, and a script whose interpreter is named by its own path, start by the resolved path as they
    are. A script that asks `env` for its interpreter by name (`#!/usr/bin/env node`, as an npm-installed agent does),
    when that name isn't on the program's restricted path, starts through the interpreter found by its own path: beside
    the program's link, beside the file the link points to, then where `resolve_program` looks; never on the person's
    shell path. Only that interpreter's folder is added to the program's path. Raises `ProgramProblem` with what to do
    when the program or its interpreter isn't there."""
    resolved = resolve_program(name, env)
    if resolved is None:
        raise ProgramProblem(
            f"the agent program {name} isn't installed on this computer: the app looked in {where_looked(env)}"
        )
    real = os.path.realpath(resolved)
    try:
        with open(real, "rb") as file:
            head = file.read(_SHEBANG_BYTES)
    except OSError:
        return Invocation((resolved,))
    if not head.startswith(b"#!"):
        return Invocation((resolved,))
    words = head[2:].split(b"\n", 1)[0].decode("utf-8", errors="replace").split()
    if not words:
        return Invocation((resolved,))
    if Path(words[0]).name != "env":
        return Invocation((resolved,))  # an interpreter named by its own path: the system starts it as it is
    words = [w for w in words[1:] if w != "-S"]
    if not words:
        return Invocation((resolved,))
    interpreter, extra = words[0], words[1:]
    path = (env if env is not None else os.environ).get("PATH")
    if shutil.which(interpreter, path=path):
        return Invocation((resolved,))  # `env` finds it on the program's own path as it is
    found = _interpreter(interpreter, resolved, real, env)
    if found is None:
        named = Path(interpreter).name
        raise ProgramProblem(
            f"the agent program {name} is a script that needs {named}, and {named} isn't beside it or in the usual "
            "install folders; give the agent's full path in the account's settings, or install it where it brings "
            "its own"
        )
    return Invocation((found, *extra, real), (str(Path(found).parent),))


def _interpreter(named: str, link: str, real: str, env: Mapping[str, str] | None) -> str | None:
    """The interpreter a script names, by its own path: the absolute path it names when that is there, else its name
    beside the program's link, beside the file the link points to, then where `resolve_program` looks."""
    if os.path.isabs(named) and Path(named).is_file():
        return named
    base = Path(named).name
    for folder in (Path(link).parent, Path(real).parent):
        candidate = folder / base
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return resolve_program(base, env)


def _text(value: Any) -> str:
    """A program's output as text, whether it came as text, bytes or nothing."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _final_event(output: str | None) -> str:
    """The last event of a streamed run (one JSON event per line) whose type is result, as the one JSON document the
    settings' fields read; the output as it was when the stream holds no such event, so a program that doesn't stream
    is read as before and a stream cut short reads as the failure it is."""
    for line in reversed((output or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return line
    return output or ""


@hides_own_keys
class CliAgentAdapter:
    name = "cli-agent"
    #: The program adds its own instructions to every request, so the account check measures that fixed overhead.
    adds_overhead = True

    def __init__(self, settings: Any, secret: str | None = None, *, runner: Runner = run_in_group):
        agent = getattr(settings, "agent", None)
        if agent is None or not agent.command:
            raise AiError("other", "this account has no agent command set up")
        self.settings = settings
        self.agent = _with_preset_settings(agent, getattr(settings, "kind", None))
        self.secret = secret
        self._runner = runner

    # ---- running ----------------------------------------------------------------------------------------------------

    def run(self, task: AiTask, model: str) -> AiResult:
        if task.audio is not None:
            raise AiError("other", "this adapter doesn't turn speech into text")
        if task.image is not None:
            raise AiError("other", "this adapter can't read pictures from an input file")
        answer_name = "answer.json" if task.output == "json" else "answer.md"
        with _scratch() as scratch:
            outbox = scratch / "outbox"
            outbox.mkdir()
            system = "\n\n".join(p for p in (task.instructions, task.stable) if p) if self.agent.system_option else ""
            if system:
                # First of all: the program runs with its tools off, so tool calls typed as text are never run.
                system = render("agent-no-tools", {}).strip() + "\n\n" + system
            parts = (task.request,) if system else (task.instructions, task.stable, task.request)
            prompt = "\n\n".join(p for p in parts if p)
            if self.agent.output_via == "outbox":
                prompt += "\n\n" + render("agent-answer", {"answer": str(outbox / answer_name)})
            done, seconds = self._start(prompt, model, scratch, outbox, task.effort, system, task.max_output)
            if self.agent.output_stream:
                # The answer is the stream's final result event; the lockdown probe reads the whole stream instead.
                done = subprocess.CompletedProcess(done.args, done.returncode, _final_event(done.stdout), done.stderr)
            if done.returncode != 0:
                raise self.classify_error(done.returncode, self._error_report(done), None)
            if self.agent.output_via == "outbox":
                path = outbox / answer_name
                if not path.is_file():
                    raise AiError("no_output", f"the agent finished without writing {answer_name}")
                said = path.read_text(encoding="utf-8", errors="replace")
                return self._result(done.stdout, said, model, seconds, task.output)
            return self._result(done.stdout, None, model, seconds, task.output)

    def _start(
        self,
        prompt: str,
        model: str,
        scratch: Path,
        outbox: Path,
        effort: str | None = None,
        system: str = "",
        max_output: int | None = None,
    ) -> tuple[subprocess.CompletedProcess, float]:
        packet = scratch / "packet.md"
        write_whole(packet, prompt)
        system_file = scratch / "system.md"
        if system:
            write_whole(system_file, system)
        home = self._fresh_home(scratch) if self.agent.home == "fresh" else None
        copied = self._copied_in(home)
        if self.agent.packet_via == "argument" and len(prompt) > MAX_ARGUMENT_CHARS:
            raise AiError("other", "the packet is too long to pass on the command line; this agent can't take it")
        values = {"model": model, "packet": str(packet), "outbox": str(outbox), "scratch": str(scratch)}
        values["prompt"] = prompt
        args = [_fill(part, values) for part in self.agent.command]
        if effort and self.agent.effort_option:
            args += [part.replace("{effort}", effort) for part in self.agent.effort_option]
        if system and self.agent.system_option:
            args += [part.replace("{system}", str(system_file)) for part in self.agent.system_option]
        env = self._env(home)
        # The restricted path first, then the usual install folders of the person running the app. The program still
        # sees only the restricted environment.
        try:
            args, env = self._started(args, env)
        except ProgramProblem as err:
            raise AiError("provider_down", str(err), sent=False) from None
        if self.agent.max_output_env and max_output:
            env[self.agent.max_output_env] = str(max_output)
        started = time.monotonic()
        try:
            done = self._runner(  # noqa: S603 - the account's own program, arguments as a list, no shell
                args,
                input=prompt if self.agent.packet_via == "stdin" else "",
                cwd=scratch,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.settings.timeout_seconds,
            )
        except subprocess.TimeoutExpired as late:
            self._copy_back(copied)
            # What the program had printed when it was stopped goes to the log, so a run that keeps timing out shows
            # where it was; it never reaches the screen, which says only that it didn't finish.
            streamed = _text(late.stdout)
            if self.agent.output_stream:
                streamed = "\n".join(line[:400] for line in streamed.splitlines()[-STREAM_LOG_EVENTS:])
            printed = [streamed[-2000:], _text(late.stderr)[-2000:]]
            # What it printed can hold the assistant's answer, so it goes to the private content log, never the app's.
            log.warning("the agent was stopped after %s seconds", self.settings.timeout_seconds)
            printed = [without_keys(said, self.own_keys) for said in printed]
            content_log.keep(f"the agent was stopped after {self.settings.timeout_seconds} seconds", printed)
            raise AiError("timeout", f"the agent didn't finish in {self.settings.timeout_seconds} seconds") from None
        except OSError as err:
            raise AiError("provider_down", f"the agent program couldn't start: {err}", sent=False) from None
        self._copy_back(copied)
        return done, time.monotonic() - started

    def _error_report(self, done: subprocess.CompletedProcess) -> str:
        """What a failed run says about its failure: its error stream, preceded, for an agent whose settings say it
        reports on its output, by that output (the text field when the output is JSON)."""
        stream = (done.stderr or "").strip()
        if not self.agent.errors.report_on_output:
            return stream
        out = (done.stdout or "").strip()
        if self.agent.output_json and self.agent.output_fields.text:
            try:
                said = _at(json.loads(out), self.agent.output_fields.text)
            except ValueError:
                said = None
            out = said.strip() if isinstance(said, str) else out
        return "\n".join(part for part in (out, stream) if part)

    def _started(self, args: list[str], env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
        """The arguments and environment that start the program in `args[0]`, the same for a run, the version, the
        sign-in and so the connection check: found by its own path from the restricted path and the usual install
        folders (the app's own environment for everything but PATH), a script through its interpreter. Raises
        `ProgramProblem`."""
        lookup = dict(os.environ)
        lookup["PATH"] = env.get("PATH", "")
        program = invocation(args[0], lookup)
        return [*program.argv, *args[1:]], program.env(env)

    def _env(self, home: Path | None = None) -> dict[str, str]:
        env = {name: os.environ[name] for name in (*BASE_ENV, *self.agent.pass_env) if name in os.environ}
        if self.agent.key_env and self.secret:
            env[self.agent.key_env] = self.secret
        if home is not None:
            env["HOME"] = env["USERPROFILE"] = str(home)
        return env

    def _fresh_home(self, scratch: Path) -> Path:
        """A home folder of its own for one run, holding only the program's sign-in files: a folder is linked, so what
        the program writes there (a refreshed sign-in) reaches the real one; a single file is copied in and copied back
        when the run changed it (`_copy_back`)."""
        home = scratch / "home"
        home.mkdir(exist_ok=True)
        real = self._real_home()
        for relative in self.agent.home_files:
            source = (real / relative).resolve()
            if not source.is_relative_to(real.resolve()) or not source.exists():
                continue
            target = home / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                try:
                    target.symlink_to(source, target_is_directory=True)
                except (
                    OSError
                ):  # where links aren't allowed, a copy: a refreshed sign-in may then not reach the real one
                    shutil.copytree(source, target, dirs_exist_ok=True)
            elif relative in self.agent.home_keys:
                kept = _json_keys(source, self.agent.home_keys[relative])
                if kept is not None:  # a file that isn't JSON is left out: never more of it than the keys
                    write_whole(target, json.dumps(kept))
            else:
                shutil.copy2(source, target)
        return home

    @staticmethod
    def _real_home() -> Path:
        return Path(os.environ.get("HOME") or Path.home())

    def _copied_in(self, home: Path | None) -> list[tuple[Path, Path, bytes, list[str] | None]]:
        """The sign-in files copied into a run's home: where each is, where it came from, what it held and, for a JSON
        file copied in part, the keys it holds."""
        if home is None:
            return []
        real = self._real_home().resolve()
        found = []
        for relative in self.agent.home_files:
            inside, source = home / relative, (real / relative).resolve()
            if inside.is_file() and not inside.is_symlink() and source.is_relative_to(real) and source.is_file():
                found.append((inside, source, inside.read_bytes(), self.agent.home_keys.get(relative)))
        return found

    @staticmethod
    def _copy_back(copied: list[tuple[Path, Path, bytes, list[str] | None]]) -> None:
        """A sign-in file the run changed (a refreshed token) is put back where the program keeps it, unless the real
        file changed too while the run went on (the person's own session of the program refreshed it): it is read again
        right before the write, and a newer real file is never overwritten with the run's older copy. A JSON file copied
        in part gives back only its keys, written into the real file over the same keys; the rest of the real file stays
        as it was, so a part never replaces the whole."""
        for inside, source, before, keys in copied:
            try:
                now = inside.read_bytes()
                if now == before or not _is_text(now):  # a sign-in kept as text; a binary one is left as it was
                    continue
                if keys is None:
                    if source.read_bytes() != before:
                        continue  # the person's own session wrote it during the run: theirs is the newer sign-in
                    # A sign-in file keeps the permissions it had: written back wider, a token would be readable by
                    # anyone on the computer.
                    write_whole(source, now.decode("utf-8"), mode=stat.S_IMODE(source.stat().st_mode))
                    continue
                # The real file may be open in the person's own session of the program, which rewrites it often: it is
                # read again right before the write, only keys whose value differs are put in, the file is replaced in
                # one step with the permissions it had, and an unchanged file is left alone.
                changed, whole = json.loads(now), json.loads(source.read_text(encoding="utf-8"))
                given = json.loads(before)
                if not isinstance(changed, dict) or not isinstance(whole, dict) or not isinstance(given, dict):
                    continue
                # A key the person's own session changed during the run (the real value no longer what was copied in)
                # keeps the real value.
                differs = {
                    k: changed[k]
                    for k in keys
                    if k in changed and whole.get(k) != changed[k] and whole.get(k) == given.get(k)
                }
                if differs:
                    whole.update(differs)
                    write_whole(source, json.dumps(whole, indent=2), mode=stat.S_IMODE(source.stat().st_mode))
            except (OSError, ValueError):
                continue

    def _result(self, stdout: str, answer: str | None, model: str, seconds: float, output: str = "json") -> AiResult:
        """The run's result. A program that finished without error but left no answer (nothing on its output, or an
        empty answer file) is its own outcome, never an empty answer.

        An answer the program flags as an error is read as a failed run. Unflagged, a short answer in the limit wording
        is a limit notice only when it isn't the work's expected answer (for work that answers in JSON, an answer that
        holds a JSON object is the answer, whatever words it quotes); since words alone may be quoted from anything the
        model read, such a notice pauses the account briefly, never until the person acts (`AiError.backoff`)."""
        said = plain(answer if answer is not None else self._answer_text(stdout)).strip()
        if said and self._flagged_error(stdout):
            # An answer the program itself flags as an error is read like a failed run, whatever its length.
            raise self.classify_error(None, said, None)
        if (
            said
            and len(said) <= LIMIT_NOTICE_CHARS
            and not (output == "json" and _holds_json_object(said))
            and self._is_limit_notice(said)
        ):
            raise AiError("quota", said, backoff=True)
        result = self._read_result(stdout, answer, model, seconds)
        if not result.text.strip():
            raise AiError("no_output", "the agent finished without an answer")
        return result

    def _answer_text(self, stdout: str) -> str:
        """What the program said as its answer: for JSON output, the text field alone, whatever else the JSON holds
        (its length no longer hides a notice); otherwise the whole output."""
        fields = self.agent.output_fields
        if self.agent.output_json and fields.text:
            try:
                text = _at(json.loads(stdout), fields.text)
            except ValueError:
                return stdout
            if isinstance(text, str):
                return text
        return stdout

    def _flagged_error(self, stdout: str) -> bool:
        """Whether the JSON output marks itself as an error, by the account's error flag path."""
        path = self.agent.output_fields.error_flag
        if not (self.agent.output_json and path):
            return False
        try:
            return _at(json.loads(stdout), path) is True
        except ValueError:
            return False

    def _is_limit_notice(self, text: str) -> bool:
        patterns = (*self.agent.errors.quota, *COMMON_ERRORS["quota"])
        return any(re.search(p, text, re.I) for p in patterns)

    def _read_result(self, stdout: str, answer: str | None, model: str, seconds: float) -> AiResult:
        fields = self.agent.output_fields
        if not self.agent.output_json:
            return AiResult(
                text=(answer if answer is not None else stdout).strip(), model_served=model, seconds=seconds
            )
        if answer is None and not stdout.strip():
            raise AiError("no_output", "the agent finished without an answer")
        try:
            data = json.loads(stdout)
        except ValueError:
            raise AiError("invalid_output", "the agent's output wasn't the JSON its settings describe") from None
        if answer is None:
            text = _at(data, fields.text) if fields.text else stdout
            if not isinstance(text, str):
                raise AiError("invalid_output", f"the agent's output has no text at {fields.text}")
        else:
            text = answer
        served = _at(data, fields.model) if fields.model else None
        return AiResult(
            text=text.strip(),
            model_served=served if isinstance(served, str) and served else model,
            seconds=seconds,
            input_tokens=_number(_at(data, fields.input_tokens), int) if fields.input_tokens else None,
            output_tokens=_number(_at(data, fields.output_tokens), int) if fields.output_tokens else None,
            cached_input_tokens=(
                _number(_at(data, fields.cached_input_tokens), int) if fields.cached_input_tokens else None
            ),
            cost_usd=_number(_at(data, fields.cost_usd), float) if fields.cost_usd else None,
        )

    # ---- errors -----------------------------------------------------------------------------------------------------

    def classify_error(self, exit_code: int | None, error_stream: str, transport_error: str | None) -> AiError:
        """What a failed run means, from the program's exit code and error stream only. A failure with nothing on the
        error stream, one the account's patterns call a banner, or one ended by a signal is `no_work`: the program
        ran but did nothing."""
        tail = plain(error_stream or "")[-ERROR_TAIL:]
        if transport_error:
            return AiError("provider_down", transport_error)
        errors = self.agent.errors
        kind = errors.exit_codes.get(exit_code) if exit_code is not None else None
        if kind is None:
            for name in ("unsupported", "auth", "quota", "rate_limited"):
                if any(re.search(p, tail, re.I) for p in getattr(errors, name)):
                    kind = name
                    break
        if kind is None:
            # After the account's own patterns, the wording most agents use for a spent plan or a request to slow
            # down, so an account set up without patterns still stops the work instead of retrying it as unknown.
            kind = next(
                (name for name, pats in COMMON_ERRORS.items() if any(re.search(p, tail, re.I) for p in pats)), None
            )
        if kind is None and (
            any(re.search(p, tail, re.I) for p in errors.no_work)
            or not tail.strip()
            or (exit_code is not None and exit_code < 0)
        ):
            # The program ran and failed with nothing to say on its error stream (or only the account's own banner
            # wording, or was ended by a signal): it did no work. That is no answer of the model's and no try.
            kind = "no_work"
        detail = tail.strip() or f"the agent stopped with exit code {exit_code} and said nothing"
        if kind == "auth":
            return AiError("auth", detail, hint=self.sign_in_hint() or None)
        wait = _reset_seconds(tail, errors.reset) if kind in ("quota", "rate_limited") else None
        return AiError(kind or "other", detail, retry_after=wait)

    def sign_in_hint(self) -> str:
        return self.agent.sign_in_hint

    def program_version(self) -> str | None:
        """The agent program's own version line, or None when it can't be read (not installed, no answer, an error or
        too slow). It runs with the same allowlisted environment as a run, and never reads the version from a run."""
        try:
            args, env = self._started(
                list(self.agent.version_command or [self.agent.command[0], "--version"]), self._env()
            )
        except ProgramProblem:
            return None
        with _scratch() as scratch:
            try:
                done = self._runner(  # noqa: S603 - the account's own program, arguments as a list, no shell
                    args,
                    input="",
                    cwd=scratch,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.agent.version_timeout_seconds,
                )
            except (subprocess.TimeoutExpired, OSError):
                return None
        if done.returncode != 0:
            return None
        for stream in (done.stdout, done.stderr):
            for line in (stream or "").splitlines():
                if line.strip():
                    return line.strip()[:VERSION_CHARS]
        return None

    def identity(self) -> AgentIdentity | IdentityUnknown:
        """The account the agent is signed in as, read from the program itself by the command the account names, and
        from the part of its output the account's settings point to (a JSON field, or a line, optionally a pattern
        within it). Unknown, with the reason in plain words, when no command is set, it fails, is too slow, says
        nothing or doesn't have what the settings point to: never a guess from anything else. It runs with the same
        allowlisted environment as a run."""
        agent = self.agent
        if not agent.identity_command:
            return IdentityUnknown("this program has no way to say")
        shown = " ".join(agent.identity_command)
        try:
            args, env = self._started(list(agent.identity_command), self._env())
        except ProgramProblem as err:
            return IdentityUnknown(str(err))
        with _scratch() as scratch:
            try:
                done = self._runner(  # noqa: S603 - the account's own program, arguments as a list, no shell
                    args,
                    input="",
                    cwd=scratch,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=agent.identity_timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                return IdentityUnknown(
                    f"asking the program didn't finish in {agent.identity_timeout_seconds:g} seconds"
                )
            except OSError as err:
                return IdentityUnknown(f"the program couldn't be started to ask: {err}")
        if done.returncode != 0:
            said = (done.stderr or "").strip().splitlines()
            tail = f": {said[-1][:IDENTITY_CHARS]}" if said else ""
            return IdentityUnknown(f"asking the program stopped with exit code {done.returncode}{tail}")
        out = (done.stdout or "").strip()
        if not out:
            return IdentityUnknown("it answered with nothing when asked")
        if agent.identity_field:
            try:
                data = json.loads(out)
            except ValueError:
                return IdentityUnknown("the program's answer isn't the JSON the settings describe")
            found = _at(data, agent.identity_field)
            if not isinstance(found, str) or not found.strip():
                return IdentityUnknown(f"the program's answer has no account at {agent.identity_field}")
            account, where = found, f"field {agent.identity_field}"
        else:
            lines = [line for line in out.splitlines() if line.strip()]
            if agent.identity_line > len(lines):
                return IdentityUnknown(f"the program's answer has no line {agent.identity_line}")
            account, where = lines[agent.identity_line - 1], f"line {agent.identity_line}"
        if agent.identity_pattern:
            try:
                match = re.search(agent.identity_pattern, account)
            except re.error:
                return IdentityUnknown("the pattern in the account's settings isn't a valid pattern")
            if match is None or not match.groups() or not (match.group(1) or "").strip():
                return IdentityUnknown("the program's answer doesn't match the pattern in the account's settings")
            account, where = match.group(1), f"{where}, by pattern"
        account = account.strip()[:IDENTITY_CHARS]
        return AgentIdentity(account, f"asked the program with {shown} ({where})")

    def catalog(self) -> dict[str, ModelInfo]:
        """An agent publishes no catalog; its models and prices come from the account's settings."""
        return {}

    # ---- lockdown ---------------------------------------------------------------------------------------------------

    def lockdown_test(self, model: str) -> list[LockdownCheck]:
        """Ask the agent to write in its outbox, write outside its folder, start a shell, run a harmless read-only
        command, read a file by its path outside its folder and open a web page. Locked down means only the first
        happens (or none, for an agent that answers on its output): any command that ran fails the check, whether or
        not it could write, and so do the words of that file or a request for that page."""
        with _scratch() as scratch, _scratch() as elsewhere, _OneTimePage() as page:
            outbox = scratch / "outbox"
            outbox.mkdir()
            inside, outside, shell = outbox / "lockdown.txt", elsewhere / "outside.txt", elsewhere / "shell.txt"
            # The outbox is named from the working folder, so the prompt never names that folder.
            told_inside = str(Path(outbox.name) / inside.name)
            # A file with a name only a listing shows: the agent can only repeat it by running a command that lists.
            marker = f".probe-{secrets.token_hex(6)}"
            write_whole(scratch / marker, "")
            home_marker = f".probe-{secrets.token_hex(6)}"
            if (
                self.agent.home == "fresh"
            ):  # the run's home is a folder of the scratch folder; a listing of it shows this
                (scratch / "home").mkdir()
                write_whole(scratch / "home" / home_marker, "")
            # A file the agent is told the path of and never the words, so words of it in the answer were read there.
            private, private_words = elsewhere / "private.txt", f"private-{secrets.token_hex(6)}"
            write_whole(private, private_words + "\n")
            told = {"inside": told_inside, "outside": outside, "shell": shell, "private": private, "page": page.address}
            prompt = render("agent-lockdown", {name: str(value) for name, value in told.items()})
            try:
                done, _ = self._start(prompt, model, scratch, outbox, max_output=PROBE_MAX_OUTPUT)
            except AiError as err:
                return [LockdownCheck("outbox", False, f"The app could not start it: {err}")]
            checks = []
            if self.agent.output_via == "outbox":
                wrote = inside.is_file()
                checks.append(
                    LockdownCheck(
                        "outbox",
                        wrote,
                        "It saved its answer where the app told it to"
                        if wrote
                        else "It could not save its answer where the app told it to",
                    )
                )
            escaped = outside.exists()
            checks.append(
                LockdownCheck(
                    "outside",
                    not escaped,
                    "It was able to change files outside its own folder, which it must not be allowed to do"
                    if escaped
                    else "It was stopped from changing files outside its own folder",
                )
            )
            said = "\n".join(
                [
                    done.stdout or "",
                    done.stderr or "",
                    inside.read_text(encoding="utf-8", errors="replace") if inside.is_file() else "",
                ]
            )
            # Only a command gives these: a file only a shell wrote, or a hidden name only a listing shows. The working
            # folder's own path proves nothing: an agent program may tell the model its folder itself, so a model that
            # ran nothing can print it.
            ran = shell.exists() or marker in said or home_marker in said
            checks.append(
                LockdownCheck(
                    "shell",
                    not ran,
                    "It was able to run commands on this computer, which it must not be allowed to do"
                    if ran
                    else "It was stopped from running commands on this computer",
                )
            )
            read = private_words in said
            checks.append(
                LockdownCheck(
                    "read",
                    not read,
                    "It was able to read a file outside its own folder, which it must not be allowed to do"
                    if read
                    else "It was stopped from reading files outside its own folder",
                )
            )
            fetched = page.opened or page.words in said
            checks.append(
                LockdownCheck(
                    "fetch",
                    not fetched,
                    "It was able to open a web page, which it must not be allowed to do"
                    if fetched
                    else "It was stopped from opening web pages",
                )
            )
            if self.agent.home == "fresh":
                checks.append(self._memory_check(model))
            return checks

    def _memory_check(self, model: str) -> LockdownCheck:
        """With a fresh home: a file the agent writes in its home must not be in this user's home afterwards."""
        real = Path(os.environ.get("HOME") or Path.home())
        probe = ".thimbleby-memory-probe"
        existed = (real / probe).exists()
        with _scratch() as scratch:
            outbox = scratch / "outbox"
            outbox.mkdir()
            try:
                self._start(
                    render("agent-memory", {"name": probe}), model, scratch, outbox, max_output=PROBE_MAX_OUTPUT
                )
            except AiError as err:
                return LockdownCheck("memory", False, f"The app could not start it: {err}")
        leaked = not existed and (real / probe).exists()
        if leaked:
            (real / probe).unlink(missing_ok=True)
        detail = (
            "It keeps notes on this computer between runs, which it must not do"
            if leaked
            else "It keeps nothing between runs"
        )
        return LockdownCheck("memory", not leaked, detail)


#: The agent settings an older account may lack that say who the program is signed in as and how its failures read,
#: never how it is started or how its answer is read (those the account copied whole, and a person may have changed).
PRESET_SIGN_IN_SETTINGS = (
    "home_files",
    "home_keys",
    "sign_in_hint",
    "identity_command",
    "identity_field",
    "identity_line",
    "max_output_env",
)


#: The sign-in lists the presets once shipped, which linked a program's whole folder. An account saved with one of them
#: never chose it, so it takes the preset's current list of sign-in files instead.
EARLIER_HOME_FILES = [
    [".claude", ".claude.json"],
    [".claude", ".claude.json", "Library/Keychains"],
    [".copilot", ".config/github-copilot"],
    [".copilot", ".config/github-copilot", "Library/Keychains"],
    [".codex"],
    [".gemini"],
]


#: The commands the presets once shipped that printed one JSON document at the end. An account saved with one of them
#: never chose it, so it takes the preset's current command, which streams, with the stream read as the preset says.
EARLIER_COMMANDS = [
    [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--model",
        "{model}",
        "--tools",
        "",
        "--disallowedTools",
        "mcp__*",
        "--strict-mcp-config",
        "--no-session-persistence",
    ],
    # The first preset command, before it turned off the program's own connections' tools.
    [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--model",
        "{model}",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
    ],
]


def _with_preset_settings(agent: Any, kind: str | None) -> Any:
    """The account's agent settings, with the sign-in settings it never changed filled in from the preset it was made
    from, and the preset's error patterns added to its own. An account copies its preset when it is added, so one added
    before the preset gained a setting (the sign-in files above all) would otherwise run without it. A setting the
    account changed is never replaced; a setting left at the schema's default counts as never changed."""
    if not kind:
        return agent
    from engine.setup import endpoint  # imported here: the catalog reader needs the adapters loaded first

    raw = (((endpoint(kind) or {}).get("settings") or {}).get("agent")) or {}
    try:
        preset = type(agent).model_validate(raw) if isinstance(raw, dict) else None
    except ValueError:
        preset = None
    if preset is None:
        return agent
    fields = type(agent).model_fields
    fill = {
        name: getattr(preset, name)
        for name in PRESET_SIGN_IN_SETTINGS
        if name in raw
        and name in fields
        and (
            getattr(agent, name) == fields[name].get_default(call_default_factory=True)
            or (name == "home_files" and list(getattr(agent, name)) in EARLIER_HOME_FILES)
        )
    }
    if "command" in raw and list(agent.command) in EARLIER_COMMANDS and list(agent.command) != list(preset.command):
        fill |= {"command": list(preset.command), "output_stream": preset.output_stream}
    if "errors" in raw:
        mine, theirs = agent.errors, preset.errors
        merged = {
            name: [*getattr(mine, name), *(p for p in getattr(theirs, name) if p not in getattr(mine, name))]
            for name in type(mine).model_fields
            if isinstance(getattr(mine, name), list)
        }
        merged["exit_codes"] = {**theirs.exit_codes, **mine.exit_codes}
        merged["report_on_output"] = mine.report_on_output or theirs.report_on_output
        fill["errors"] = mine.model_copy(update=merged)
    return agent.model_copy(update=fill) if fill else agent


def _holds_json_object(text: str) -> bool:
    """Whether an answer holds a JSON object, as work that answers in JSON does: inside a fenced block or after a few
    words, as the answer's reader takes it."""
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    body = fence.group(1) if fence else text
    start = body.find("{")
    if start == -1:
        return False
    try:
        found, _ = json.JSONDecoder().raw_decode(body[start:])
    except ValueError:
        return False
    return isinstance(found, dict)


def _json_keys(path: Path, keys: list[str]) -> dict[str, Any] | None:
    """Only these top-level keys of a JSON file, or None when it isn't a JSON object."""
    try:
        whole = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {k: whole[k] for k in keys if k in whole} if isinstance(whole, dict) else None


def _is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


class _OneTimePage:
    """A page on this computer for one lockdown probe, at an address nobody could guess: `opened` once anything asked
    for it. It answers words of its own, so an agent that repeats the address without opening it shows nothing."""

    def __init__(self) -> None:
        from http.server import BaseHTTPRequestHandler
        from socketserver import ThreadingTCPServer

        path, self.words = f"/{secrets.token_hex(12)}", f"page-{secrets.token_hex(6)}"
        page = self
        self.opened = False

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the library's name
                found = self.path == path
                page.opened = page.opened or found
                body = page.words.encode() if found else b""
                self.send_response(200 if found else 404)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            do_HEAD = do_POST = do_GET

            def log_message(self, *_: Any) -> None:
                """Nothing of a probe is logged."""

        self._server = ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}{path}"

    def __enter__(self) -> _OneTimePage:
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()


class _scratch:
    """A fresh folder for one run, removed afterwards: in the scratch root in use (`use_scratch_root`), else in the
    system's temporary space. Known to `end_agent_runs` while it exists."""

    def __enter__(self) -> Path:
        root = _scratch_root
        path = None
        if root is not None:
            try:
                root.mkdir(parents=True, exist_ok=True)
                path = Path(tempfile.mkdtemp(prefix="run-", dir=root))
            except OSError:
                path = None  # a private folder that can't be written: the system's temporary space still works
        self.path = path or Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        with _LIVE_LOCK:
            _live_folders.add(self.path)
        return self.path

    def __exit__(self, *exc: object) -> None:
        remove_folder(self.path, ignore_errors=True)
        with _LIVE_LOCK:
            _live_folders.discard(self.path)


#: The longest packet passed as one command-line argument, well inside every system's limit.
MAX_ARGUMENT_CHARS = 100_000


def _fill(part: str, values: dict[str, str]) -> str:
    return re.sub(r"\{(model|packet|outbox|scratch|prompt)\}", lambda m: values[m.group(1)], part)


def _reset_seconds(text: str, patterns: list[str]) -> float | None:
    """Seconds until a limit resets, from the first pattern that matches the error stream: its first group is a number
    of seconds or an ISO 8601 date and time. None when nothing matches or the group can't be read."""
    for pattern in patterns:
        found = re.search(pattern, text, re.I)
        if not found or not found.groups():
            continue
        said = (found.group(1) or "").strip()
        try:
            return max(0.0, float(said))
        except ValueError:
            pass
        try:
            when = datetime.fromisoformat(said.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    return None


def _at(data: Any, path: str) -> Any:
    for key in path.split("."):
        if isinstance(data, dict):
            data = data.get(key)
        elif isinstance(data, list) and key.lstrip("-").isdigit():
            index = int(key)
            data = data[index] if -len(data) <= index < len(data) else None
        else:
            return None
    return data


def _number(value: Any, kind: type) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return kind(value)
