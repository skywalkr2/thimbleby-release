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

from engine.ai.adapters.cli_agent import CliAgentAdapter, ProgramProblem, invocation
from engine.ai.task import AiError, IdentityUnknown
from engine.config.schema import AgentSettings, ProviderSettings
from engine.setup import known_endpoints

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


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """`~/.local/bin/<program>` linked to the agent's own script, and its interpreter `fakenode` beside the link, as
    Homebrew links an npm agent beside `node`. Returns the link, the script and the interpreter."""
    home = tmp_path / "home"
    package = home / ".fake-agent" / "lib"
    package.mkdir(parents=True)
    script = package / "cli.js"
    script.write_text(AGENT)
    script.chmod(0o755)
    bin_folder = home / ".local" / "bin"
    bin_folder.mkdir(parents=True)
    link = bin_folder / PROGRAM
    link.symlink_to(Path("..") / ".." / ".fake-agent" / "lib" / "cli.js")
    interpreter = bin_folder / "fakenode"
    interpreter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    interpreter.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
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
    program.write_text("#!/bin/sh\necho ok\n")
    program.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", RESTRICTED)
    started = invocation("native-agent")
    assert started.argv == (str(program),) and started.path_folders == ()
    assert started.env({"PATH": RESTRICTED})["PATH"] == RESTRICTED
    assert json.dumps(list(started.argv))  # plain strings, nothing else to start
