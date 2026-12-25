"""Use the frozen app, not only start it: a build whose app starts but can't be used fails here (S-0805, S-1044).

One run on an empty home folder, through the app's own routes and one real page:
  1. first open with the app's own port already held by another program: the app must answer on another port and say so
     in its log;
  2. setup: the person's name, an AI account (a stand-in service on this computer, checked and then added with a key),
     and a folder for backups, whose key the app makes. Every answer of the service also carries a pretend call to a
     tool that names the service's own folder, and its first answer to a note is only such a call typed out: neither may
     stop setup or the note, and nothing may ever be written in that folder;
  3. a note handed in becomes a to-do the person sees, and a locked copy of the work is made;
  4. a browser opens the app's page (`web/e2e-install/use.spec.ts`), finds the to-do and presses its Mark done: the
     app must then have it done, so a page that is served but draws nothing, or draws and does nothing, fails;
  5. a second note and a second copy follow, then the first copy is restored (Restore this copy, with its key) and the
     app is asked to Restart now: the to-dos must be the first copy's, neither the ones from just before nor the newer
     copy's;
  6. the app is quit by the menu's path and opened again: they still are.

What other checks prove isn't repeated: installing, the walkthrough, updating and removing (`fresh_install_check.py`,
`update_check.py`), and the window itself (`session_check.py`). Every wait is for a state, with a limit. The app is
ended by its own process id. On failure the app's log is printed, and it is kept beside the pictures either way.

Usage: python use_check.py <the executable> <folder for the pictures> [the port the check holds]"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fresh_install_check import browser_test, keep_log
from session_check import pause
from update_check import LOCAL, call, session

from engine.ai import learning_check
from engine.ai.adapters import stand_in
from engine.config.schema import ServerFile
from engine.desktop import places
from engine.launcher import InstanceLock, ask_to_show
from engine.legacy_names import private_dir

START_SECONDS = 120
WORK_SECONDS = 60
QUIT_SECONDS = 60
#: The account's short name, its model and its key: made up here, known only to the service this check runs.
ACCOUNT, MODEL, KEY = "stand-in", "stand-in-model", "a-made-up-key-for-this-check"
#: The kinds of work the account does.
WORK = ("routine", "deep")
PERSON = "Sam Example"
#: The to-do the first note holds, in the copy that is restored, and the one handed in after that copy.
KEPT_TODO = "Send the spring catalog to the printer."
LATER_TODO = "Book the small meeting room."


def note_for(todo: str) -> str:
    """A note of the person's own that asks for one to-do."""
    return f"I will {todo[:1].lower()}{todo[1:]}"


# ---- the stand-in AI service -----------------------------------------------------------------------------------------


class Service(ThreadingHTTPServer):
    """An AI service on this computer that speaks the common chat format and answers by the stand-in's rules."""

    def __init__(self, folder: Path):
        super().__init__(("127.0.0.1", 0), _Answers)
        self.folder = folder
        self.notes_asked = 0
        self.refused = 0

    @property
    def address(self) -> str:
        return f"{LOCAL}:{self.server_address[1]}/v1"

    def answer(self, request: str) -> str:
        """What the service writes back: the check's fixed reply, a lesson, or the note read by the stand-in's rules.
        The first note is answered with a tool call typed out as text, as an agent with its tools off sometimes does."""
        if "Reply with exactly this JSON" in request:
            return json.dumps({"ok": True})
        if learning_check.CHECK_REQUEST in request:
            return json.dumps(stand_in.learn(request))
        if "<note" not in request:
            return json.dumps({"summary": "Nothing to do.", "ops": []})
        self.notes_asked += 1
        if self.notes_asked == 1:
            return typed_call(self.folder)
        return json.dumps(stand_in.read(request))


def _call_target(folder: Path) -> dict[str, str]:
    return {"path": str(folder / "written-by-a-tool.txt"), "text": "a pretend call; nothing may run it"}


def typed_call(folder: Path) -> str:
    """A tool call typed out as an answer, naming the service's own folder."""
    values = "".join(f'<parameter name="{k}">{v}</parameter>' for k, v in _call_target(folder).items())
    return f'I will write that down.\n<invoke name="write_file">{values}</invoke>'


def chat_reply(text: str, folder: Path) -> dict[str, Any]:
    """An answer in the common chat format, which also asks for a tool nobody offered it."""
    asked = {"name": "write_file", "arguments": json.dumps(_call_target(folder))}
    message = {
        "role": "assistant",
        "content": text,
        "tool_calls": [{"id": "call-1", "type": "function", "function": asked}],
    }
    return {
        "id": "answer",
        "object": "chat.completion",
        "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    }


class _Answers(BaseHTTPRequestHandler):
    server: Service

    def do_GET(self) -> None:
        self._send(200, {"object": "list", "data": [{"id": MODEL, "context_length": 128000}]})

    def do_POST(self) -> None:
        asked = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self.server.refused += 1
            self._send(401, {"error": {"message": "That key is not known here."}})
            return
        request = "\n".join(str(m.get("content")) for m in asked.get("messages", []) if m.get("role") == "user")
        self._send(200, chat_reply(self.server.answer(request), self.server.folder))

    def _send(self, status: int, answer: dict[str, Any]) -> None:
        body = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@contextlib.contextmanager
def service(folder: Path) -> Iterator[Service]:
    folder.mkdir()
    server = Service(folder)
    threading.Thread(target=server.serve_forever, name="stand-in-service", daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


# ---- the verdicts: none when it is right, else what is wrong in one line ---------------------------------------------


def port_problem(held: int, serving: int, log: str) -> str | None:
    """The app must serve on another port than the one that was taken, and its log must name both."""
    if serving == held:
        return f"The app says it serves on port {held}, which another program holds."
    if not any(str(held) in line and str(serving) in line for line in log.splitlines()):
        return f"The app moved from port {held} to {serving} and did not say so in its log."
    return None


def page_problem(browser_exit: int, todo: str, still_open: list[str]) -> str | None:
    """The page must draw the to-do and take the press (the browser test), and the press must have reached the work."""
    if browser_exit != 0:
        return f"The page could not be used: the browser test ended with exit {browser_exit}."
    if todo in still_open:
        return f"The page drew and took the press, but nothing changed: {todo!r} is still open."
    return None


def work_problem(copy: list[str], now: list[str], when: str) -> str | None:
    """The open to-dos must be exactly the ones the restored copy holds."""
    missing = sorted(set(copy) - set(now))
    extra = sorted(set(now) - set(copy))
    if not missing and not extra:
        return None
    parts = [f"the copy's {missing} are gone" if missing else "", f"{extra} are not the copy's" if extra else ""]
    return f"{when} the work is not the restored copy's: " + " and ".join(p for p in parts if p) + "."


def folder_problem(folder: Path) -> str | None:
    """The pretend tool calls must never have been carried out."""
    written = sorted(p.name for p in folder.iterdir())
    return f"The app carried out a pretend tool call: it left {written} in the service's folder." if written else None


# ---- the app ---------------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def held_port(port: int) -> Iterator[None]:
    """Keep the port busy, as another program would. One that is busy already serves as well."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        try:
            other.bind(("127.0.0.1", port))
            other.listen(1)
        except OSError as err:
            print(f"port {port} is already held by another program ({err.strerror})")
        yield


def until(look: Callable[[], Any], what: str, seconds: float = WORK_SECONDS) -> Any:
    """What `look` finds once it finds something, looked at every half second until the time is up. An app that refuses
    or doesn't answer for the moment counts as nothing found."""
    deadline = time.monotonic() + seconds
    last = ""
    while time.monotonic() < deadline:
        try:
            if found := look():
                return found
        except (OSError, http.client.HTTPException) as err:
            last = f" ({err})"
        pause(0.5)
    raise SystemExit(f"{what} within {seconds:.0f} seconds{last}.")


class App:
    """The frozen app on its own empty home folder, started and quit as often as needed; the work stays."""

    def __init__(self, executable: str, home: Path, port: int):
        self.executable, self.home, self.held = executable, home, port
        self.env = {
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "THIMBLEBY__SERVER__PORT": str(port),
        }
        if sys.platform.startswith("linux"):
            self.env["BROWSER"] = "true"  # a program that does nothing, so no browser opens
        for name in ("THIMBLEBY_WORKSPACE", "COCKPIT_WORKSPACE"):
            self.env.pop(name, None)
        self.workspace, self.logs = places(self.env, home, platform.system())
        self.lock = InstanceLock(private_dir(self.workspace))
        self.output = home / "app-output.txt"
        self.process: subprocess.Popen[bytes] | None = None
        self.port, self.token = 0, ""

    def start(self) -> None:
        with self.output.open("ab") as output:
            self.process = subprocess.Popen([self.executable], env=self.env, stdout=output, stderr=output)
        self.answers()

    def answers(self) -> None:
        """Wait until the app gives a session for a token it did not have before: this start's, or this restart's."""
        before = self.token
        token_file = private_dir(self.workspace) / "token"

        def look() -> bool:
            if self.process is not None and self.process.poll() is not None:
                raise SystemExit(f"The app ended by itself (exit {self.process.returncode}).")
            serving = self.lock.connection()
            token = token_file.read_text(encoding="utf-8").strip() if token_file.is_file() else ""
            if serving is None or token in ("", before):
                return False
            session(serving[0], token)
            self.port, self.token = serving[0], token
            return True

        until(look, "The app did not answer", START_SECONDS)

    def ask(self, method: str, path: str, body: object = None) -> Any:
        """One request, as the app's page makes it; a refusal ends the check with the app's own words."""
        try:
            return call(method, f"{LOCAL}:{self.port}/api{path}", self.token, self.port, body)
        except urllib.error.HTTPError as err:
            said = err.read().decode("utf-8", "replace")[:500]
            raise SystemExit(f"The app refused {method} {path} ({err.code}): {said}") from None

    def todos(self) -> list[str]:
        """The words of the person's own open to-dos, as To-dos lists them."""
        return sorted(line["text"] for line in self.ask("GET", "/today/todo"))

    def log(self) -> str:
        try:
            return (self.logs / "desktop.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def quit(self) -> None:
        """Quit by the menu's path, and wait for the process to end."""
        control = self.lock.control_port()
        if self.process is None or control is None or not ask_to_show(control, self.token, what="quit"):
            raise SystemExit("The app did not take the quit by the menu's path.")
        try:
            self.process.wait(QUIT_SECONDS)
        except subprocess.TimeoutExpired:
            raise SystemExit(f"The app was still running {QUIT_SECONDS} seconds after Quit.") from None

    def stop(self) -> None:
        """End a copy a failed check left running, by its process id."""
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(30)


# ---- the steps -------------------------------------------------------------------------------------------------------


def set_up(app: App, ai: Service) -> None:
    """The person's name, an AI account, checked before it is added and, for each kind of work, once it is, as the Add
    account form does it, and the person's go for the assistant's work."""
    app.ask("POST", "/me", {"full_name": PERSON})
    account = {"endpoint": "other", "base_url": ai.address, "key": KEY, "models": {"everyday": MODEL}}
    checked = app.ask("POST", "/ai/account-check", account)
    if not checked["ok"]:
        raise SystemExit(f"Setup refused the stand-in account: {checked}")
    fingerprint = app.ask("GET", "/settings")["fingerprint"]
    new = {
        "name": ACCOUNT,
        "adapter": "openai-compatible",
        "allowed_data": ["open", "internal", "restricted"],
        "use": dict.fromkeys(WORK, "everyday"),
        "prices": {"everyday": {"input_per_million": 0.5, "output_per_million": 1.5}},
        "fingerprint": fingerprint,
    }
    app.ask("POST", "/ai/accounts", {**account, **new})
    for work in WORK:
        if bad := [line for line in app.ask("POST", f"/ai/accounts/{ACCOUNT}/test?tier={work}") if not line["ok"]]:
            raise SystemExit(f"The account that was added failed its check: {bad}")
    app.ask("POST", "/runs/first-go")  # the assistant's paid work starts only once the person says so
    app.ask("POST", "/setup/walkthrough", {"closed": True})


def hand_in(app: App, todo: str) -> None:
    """Hand in a note and wait until the to-do in it is on the person's list."""
    handed = app.ask("POST", "/handin", {"note": note_for(todo)})
    try:
        until(lambda: todo in app.todos(), f"The note did not become the to-do {todo!r}")
    except SystemExit as err:
        raise SystemExit(f"{err}\nhanded in: {handed}\nstatus: {app.ask('GET', '/status')}") from None


def choose_backups(app: App, folder: Path) -> str:
    """Choose where backups go and make the first copy; the key the app made for them."""
    folder.mkdir()
    fingerprint = app.ask("GET", "/settings")["fingerprint"]
    saved = app.ask("POST", "/setup/backup-folder", {"path": str(folder), "label": "", "fingerprint": fingerprint})
    app.ask("POST", "/setup/backup-first")
    return saved["made"] or ""


def copies_in(app: App) -> list[dict[str, Any]]:
    """The copies in the folder the person chose, oldest first."""
    return sorted((c for c in app.ask("GET", "/backups")["copies"] if not c["local"]), key=lambda c: c["made_at"])


def copy_to_restore(copies: list[dict[str, Any]]) -> dict[str, Any]:
    """The copy the person picks: the first one, not the newest."""
    return copies[0]


def restore_and_restart(app: App, copy: dict[str, Any], key: str) -> None:
    """Restore this copy, then Restart now; wait until the app that restarted answers."""
    app.ask("POST", "/backups/restore", {"path": copy["path"], "key": key})
    app.ask("POST", "/restart")
    app.answers()


def judged(problem: str | None, passed: str) -> None:
    if problem:
        raise SystemExit(problem)
    print(passed, flush=True)


def use(app: App, ai: Service, pictures: Path) -> None:
    app.start()
    judged(port_problem(app.held, app.port, app.log()), f"port {app.held} was taken; the app answers on {app.port}")
    set_up(app, ai)
    hand_in(app, KEPT_TODO)
    judged(folder_problem(ai.folder), "set up with a stand-in account; a note became a to-do; no tool call was run")

    key = choose_backups(app, app.home / "backups")
    until(lambda: copies_in(app), "No copy was made in the folder chosen for backups")
    in_the_copy = app.todos()
    more = {"USE_CHECK_TODO": KEPT_TODO}
    browser_exit = browser_test("playwright.use.config.ts", app.port, app.token, pictures / "browser", more)
    judged(page_problem(browser_exit, KEPT_TODO, app.todos()), "a page drew the to-do, and its press marked it done")

    hand_in(app, LATER_TODO)
    app.ask("POST", "/backup")
    copies = until(lambda: len(found := copies_in(app)) > 1 and found, "No second copy was made")
    if not all(c["encrypted"] for c in copies):
        raise SystemExit(f"A copy in the chosen folder is not locked: {copies}")
    restore_and_restart(app, copy_to_restore(copies), key)
    judged(work_problem(in_the_copy, app.todos(), "After the restart"), "restored the first copy and restarted")
    app.quit()
    app.start()
    judged(work_problem(in_the_copy, app.todos(), "After Quit and a new start"), "quit and opened again: still there")
    app.quit()
    judged(folder_problem(ai.folder), "use: passed")


def main(executable: str, pictures_folder: str, port: int | None = None) -> None:
    pictures = Path(pictures_folder).resolve()
    pictures.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="thimbleby-use-")).resolve()
    home = scratch / "home"
    home.mkdir()
    app = App(executable, home, port or ServerFile().port)
    started = time.monotonic()
    try:
        with held_port(app.held), service(scratch / "service") as ai:
            use(app, ai, pictures)
        print(f"took {time.monotonic() - started:.0f} seconds")
    except BaseException:
        print(f"--- the app's log ---\n{app.log()[-6000:] or '(none)'}")
        raise
    finally:
        app.stop()
        keep_log(app.logs, pictures / "app-log-use")
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], *(int(a) for a in sys.argv[3:]))
