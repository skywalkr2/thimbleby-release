"""A command-line agent installed as a person's Mac has it, started the way a Finder-launched app starts it (S-0873,
Batch 1A): the restricted path `/usr/bin:/bin:/usr/sbin:/sbin`, the agent linked from a usual install folder, and a
script agent whose `#!/usr/bin/env` interpreter sits beside the link and nowhere on that path. Real programs run;
nothing is stubbed between the adapter and the operating system."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.ai.adapters import cli_agent
from engine.ai.adapters.cli_agent import CliAgentAdapter, ProgramProblem, invocation
from engine.ai.task import AiError, IdentityUnknown
from engine.config.schema import AgentSettings, ProviderSettings
from engine.setup import known_endpoints
from tests.platforms import set_home

RESTRICTED = "/usr/bin:/bin:/usr/sbin:/sbin"
#: A program the catalog's agents run, read from the catalog rather than written here.
PROGRAM = sorted(e["program"] for e in known_endpoints() if e["program"])[-1]
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a Mac or Linux install: links and /bin/sh")

#: The agent itself: a script (Python standing in for JavaScript), asking `env` for its interpreter by name.
AGENT = r"""#!/usr/bin/env fakenode
import json, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("fake-agent 9.9.9")
elif args == ["whoami"]:
    print(json.dumps({"account": "rowan@example.com"}))
else:
    packet = sys.stdin.read()
    print(json.dumps({"result": "answered " + str(len(packet) > 0)}))
"""


@pytest.fixture(autouse=True)
def nothing_of_this_computers(monkeypatch):
    """The folders shared by the whole computer are still named where the app looked, but hold nothing: a program really
    installed on the computer running the tests is never found in place of the test's own."""
    real = cli_agent.install_places
    shared = [Path("/usr/local/bin"), Path("/opt/homebrew/bin")]

    def places(env=None):
        return [(label, [f for f in folders if f not in shared]) for label, folders in real(env)]

    monkeypatch.setattr(cli_agent, "install_places", places)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """`~/.local/bin/<program>` linked to the agent's own script, and its interpreter `fakenode` beside the link, as
    Homebrew links an npm agent beside `node`. Returns the link, the script and the interpreter."""
    home = tmp_path / "home"
    package = home / ".fake-agent" / "lib"
    package.mkdir(parents=True)
    script = package / "cli.js"
    script.write_text(AGENT, encoding="utf-8")
    script.chmod(0o755)
    bin_folder = home / ".local" / "bin"
    bin_folder.mkdir(parents=True)
    link = bin_folder / PROGRAM
    link.symlink_to(Path("..") / ".." / ".fake-agent" / "lib" / "cli.js")
    interpreter = bin_folder / "fakenode"
    interpreter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    interpreter.chmod(0o755)
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("PATH", RESTRICTED)
    return link, script, interpreter


def account() -> ProviderSettings:
    return ProviderSettings(
        adapter="cli-agent",
        agent=AgentSettings(
            command=[PROGRAM, "-p"],
            output_json=True,
            output_fields={"text": "result"},
            version_command=[PROGRAM, "--version"],
            identity_command=[PROGRAM, "whoami"],
            identity_field="account",
        ),
    )


def task():
    from tests.test_cli_agent import task as plain_task

    return plain_task("text")


def test_a_script_agent_fails_as_build_79_did_when_started_only_by_its_path(installed):
    """The cause, shown: found by its full path under the restricted path, the script still can't start, since `env`
    finds no interpreter there."""
    link, _, _ = installed
    done = subprocess.run([str(link), "--version"], capture_output=True, text=True, env={"PATH": RESTRICTED})
    assert done.returncode == 127


def test_discovery_version_identity_and_a_run_all_start_a_script_agent_through_its_interpreter(installed, monkeypatch):
    """The whole workflow on one start: the setup's list finds the agent, and its version, its signed-in identity and a
    run all start it through its interpreter found beside the link. Only that interpreter's folder joins the path."""
    from engine import setup

    link, script, interpreter = installed
    setup.forget_programs()
    try:
        assert setup.installed_programs(recheck=True)[PROGRAM] is True
    finally:
        setup.forget_programs()
    started = invocation(PROGRAM)
    assert started.argv == (str(interpreter), str(script.resolve()))
    assert started.path_folders == (str(interpreter.parent),)
    adapter = CliAgentAdapter(account())
    assert adapter.program_version() == "fake-agent 9.9.9"
    who = adapter.identity()
    assert not isinstance(who, IdentityUnknown) and who.account == "rowan@example.com"
    assert adapter.run(task(), "m").text == "answered True"


def test_an_agent_whose_interpreter_is_nowhere_says_what_to_do_and_never_looks_set_up(installed):
    """An arrangement the app can't start is a plain, actionable problem at every step, never an apparent success."""
    _, _, interpreter = installed
    interpreter.unlink()
    with pytest.raises(ProgramProblem, match="needs fakenode"):
        invocation(PROGRAM)
    adapter = CliAgentAdapter(account())
    with pytest.raises(AiError) as stopped:
        adapter.run(task(), "m")
    assert "needs fakenode" in stopped.value.detail and "full path" in stopped.value.detail
    assert adapter.program_version() is None
    who = adapter.identity()
    assert isinstance(who, IdentityUnknown) and "needs fakenode" in who.reason


def test_a_native_agent_and_one_naming_its_interpreter_by_path_start_as_they_are(tmp_path, monkeypatch):
    """Nothing changes for a program the system starts itself: its own path, and the restricted path unchanged."""
    home = tmp_path / "home"
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True)
    program = folder / "native-agent"
    program.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    program.chmod(0o755)
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("PATH", RESTRICTED)
    started = invocation("native-agent")
    assert started.argv == (str(program),) and started.path_folders == ()
    assert started.env({"PATH": RESTRICTED})["PATH"] == RESTRICTED
    assert json.dumps(list(started.argv))  # plain strings, nothing else to start


# ---- Node version managers (S-1743) ---------------------------------------------------------------------------------


def _npm_install(folder: Path, interpreter_beside: bool = True) -> tuple[Path, Path]:
    """An npm-installed agent in a Node version manager's `bin` folder: the program a link to the package's script,
    and that folder's own `fakenode` beside it, as npm under nvm lays it out."""
    package = folder.parent / "lib" / "node_modules" / "fake-agent"
    package.mkdir(parents=True)
    script = package / "cli.js"
    script.write_text(AGENT, encoding="utf-8")
    script.chmod(0o755)
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / PROGRAM
    link.symlink_to(script)
    interpreter = folder / "fakenode"
    if interpreter_beside:
        interpreter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        interpreter.chmod(0o755)
    return link, interpreter


def test_an_agent_installed_under_nvm_is_found_from_the_newest_node_with_its_own_interpreter(tmp_path, monkeypatch):
    """A Finder-started app's path holds no version manager's folder: the newest installed version's agent is found,
    and started through the interpreter beside it."""
    home = tmp_path / "home"
    versions = home / ".nvm" / "versions" / "node"
    _npm_install(versions / "v9.11.2" / "bin")
    newest, interpreter = _npm_install(versions / "v20.1.0" / "bin")
    _npm_install(versions / "v18.19.0" / "bin")
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("PATH", RESTRICTED)
    monkeypatch.delenv("NVM_DIR", raising=False)
    started = invocation(PROGRAM)
    assert started.argv[0] == str(interpreter) and started.argv[-1] == str(newest.resolve())
    assert CliAgentAdapter(account()).program_version() == "fake-agent 9.9.9"


@pytest.mark.parametrize(
    "folder",
    [
        ".volta/bin",
        ".asdf/shims",
        ".local/share/fnm/aliases/default/bin",
        ".local/share/fnm/node-versions/v22.3.1/installation/bin",
        "appdata/npm",
    ],
)
def test_an_agent_is_found_in_each_version_managers_folder(tmp_path, monkeypatch, folder):
    home = tmp_path / "home"
    link, _ = _npm_install(home / folder)
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("PATH", RESTRICTED)
    monkeypatch.setenv("APPDATA", str(home / "appdata"))
    for name in ("NVM_DIR", "VOLTA_HOME", "FNM_DIR", "ASDF_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    assert invocation(PROGRAM).argv[-1] == str(link.resolve())


def test_an_agent_found_nowhere_says_where_the_app_looked(tmp_path, monkeypatch):
    """The message names the app's own path and each folder it looked in, so the person can see why, and it reaches
    the account check in those words, never as a network problem."""
    from engine.ai.key_check import _failure
    from engine.ai.smoke import SmokeResult, _problem

    set_home(monkeypatch, str(tmp_path / "home"))
    monkeypatch.setenv("PATH", RESTRICTED)
    monkeypatch.delenv("NVM_DIR", raising=False)
    with pytest.raises(ProgramProblem) as missing:
        invocation(PROGRAM)
    said = str(missing.value)
    for folder in ("the app's own path", "~/.local/bin", "~/.nvm/versions/node/*/bin", "~/.volta/bin", "~/.asdf/shims"):
        assert folder in said
    with pytest.raises(AiError) as stopped:
        CliAgentAdapter(account()).run(task(), "m")
    assert stopped.value.kind == "provider_down" and not stopped.value.sent
    words = _problem(stopped.value, "program")
    assert "~/.nvm/versions/node/*/bin" in words and "network" not in words
    checked = SmokeResult("routine", PROGRAM, True, False, words, error_kind="provider_down", started=False)
    reason, shown = _failure(checked, "program")
    assert shown == words and "network" not in shown
