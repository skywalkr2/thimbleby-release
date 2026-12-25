"""Start a frozen build as a person would, on an empty home folder, and check that it makes its workspace, serves the
app on this computer only, and that a second start only brings the first forward. Stops the app it started, by its
process id.

With `--git-fails` it starts the app twice on another empty home with a git that can't run (S-1505): on the Mac the
system's own git, whose developer folder points nowhere, or a stand-in that exits 1 when the system's still runs; on
Windows no git on the path at all. After each start the workspace must be whole (its settings, its database and the
Personal project in it) or, when the app did not answer, hold nothing a later start would take for a workspace.

Usage: python smoke_frozen.py [--git-fails] <the executable> [port]"""

import contextlib
import datetime
import ipaddress
import os
import platform
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

from engine.desktop import places
from engine.launcher import wait_ready
from engine.legacy_names import private_dir

#: Where the Mac's git is told its developer tools are: a folder that is not there.
NO_DEVELOPER_DIR = "/var/empty/no-developer-tools"
#: A git that fails as the system's does when no developer tools are installed.
FAILING_GIT = "#!/bin/sh\necho 'xcrun: error: no developer tools were found' >&2\nexit 1\n"
GIT_NAMES = ("git.exe", "git.cmd", "git.bat", "git")


def fetch(url: str) -> tuple[int, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=10) as response:
            return response.status, response.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, ""


def probe_program(executable: str, home: Path) -> None:
    """A packaged start whose own path is only the system's still finds a program by its bare name."""
    name = "thimbleby-probe-agent"
    folder = home / ".local" / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = folder / f"{name}.cmd"
        path.write_text("@echo off\r\n", encoding="utf-8")
    else:
        path = folder / name
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)
    probe_env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    }
    done = subprocess.run(
        [executable, "--find-program", name],
        env=probe_env,
        timeout=60,
        capture_output=True,
        text=True,
        check=False,
    )
    found = done.stdout.strip()
    if done.returncode != 0 or found != str(path):
        raise SystemExit(
            f"The app did not find {name} at {path} (exit {done.returncode}).\n{done.stdout}\n{done.stderr}"
        )


GREETING = b"* OK [CAPABILITY IMAP4rev1 AUTH=PLAIN] ready\r\n"


def make_authority(tmp: Path) -> tuple[str, Path, Path]:
    """A certificate authority made for this test, and a server certificate it signed for localhost and 127.0.0.1."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    # Wide either side of today: a test may move its clock weeks ahead, while the secure connection reads the real one.
    now, wide = datetime.datetime.now(datetime.UTC), datetime.timedelta(days=365)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test authority")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - wide)
        .not_valid_after(now + wide)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - wide)
        .not_valid_after(now + wide)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    (tmp / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "key.pem").write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return ca.public_bytes(serialization.Encoding.PEM).decode("ascii"), tmp / "cert.pem", tmp / "key.pem"


def imap_talk(secure: socket.socket) -> None:
    """A mail server's greeting, then OK to every command (a sign-in, a log-out)."""
    secure.sendall(GREETING)
    reader = secure.makefile("rb")
    for line in reader:
        tag = line.split(b" ", 1)[0]
        if b" LOGOUT" in line.upper():
            secure.sendall(b"* BYE\r\n" + tag + b" OK done\r\n")
            return
        if b" CAPABILITY" in line.upper():
            secure.sendall(b"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n")
        secure.sendall(tag + b" OK done\r\n")


@contextlib.contextmanager
def tls_server(
    tmp: Path, talk: Callable[[socket.socket], None], *, starttls: bool = False
) -> Iterator[tuple[int, str]]:
    """A server on this computer whose certificate only the returned authority signed. With `starttls` it speaks plain
    SMTP up to STARTTLS first, as an outgoing mail server does."""
    authority, cert, key = make_authority(tmp)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(10)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            with connection, contextlib.suppress(OSError):  # a client that refuses the handshake ends its turn
                connection.settimeout(10)
                if starttls:
                    connection.sendall(b"220 localhost ready\r\n")
                    plain = connection.makefile("rb")
                    for line in plain:
                        if line.upper().startswith(b"EHLO"):
                            connection.sendall(b"250-localhost\r\n250 STARTTLS\r\n")
                        elif line.upper().startswith(b"STARTTLS"):
                            connection.sendall(b"220 go ahead\r\n")
                            break
                with context.wrap_socket(connection, server_side=True) as secure:
                    talk(secure)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1], authority
    finally:
        stop.set()
        listener.close()
        thread.join(10)


def mail_trust(executable: str) -> None:
    """The frozen app's mail connections check certificates against this computer's own trust, not a certificate file
    of the computer that built it: with OpenSSL's file and folder out of reach, the app's own check reads a server's
    greeting over a secure connection. The server runs on this computer; its certificate is made here and trusted for
    this check alone (`--trust`). Without that it must be refused, so the check is not one that accepts anything."""
    folder = Path(tempfile.mkdtemp(prefix="thimbleby-tls-")).resolve()
    env = {
        **os.environ,
        "HOME": str(folder),
        "USERPROFILE": str(folder),
        "SSL_CERT_FILE": str(folder / "no-such-file.pem"),
        "SSL_CERT_DIR": str(folder / "no-such-folder"),
    }
    try:
        with tls_server(folder, imap_talk) as (port, authority):
            (folder / "authority.pem").write_text(authority, encoding="ascii")
            check = [executable, "check-secure-connection", "localhost", str(port)]
            trusted = subprocess.run(
                [*check, "--trust", str(folder / "authority.pem")],
                env=env,
                timeout=120,
                capture_output=True,
                text=True,
                check=False,
            )
            refused = subprocess.run(check, env=env, timeout=120, capture_output=True, text=True, check=False)
        if trusted.returncode != 0 or "IMAP4rev1" not in trusted.stdout:
            raise SystemExit(
                f"The app's mail trust did not reach a server it was told to trust, with no certificate file "
                f"(exit {trusted.returncode}).\n{trusted.stdout}\n{trusted.stderr[-3000:]}"
            )
        if refused.returncode != 2:
            raise SystemExit(
                f"The app's mail trust did not refuse a certificate nobody trusts (exit {refused.returncode}).\n"
                f"{refused.stdout}\n{refused.stderr[-3000:]}"
            )
        print("mail trust: " + " / ".join(trusted.stdout.strip().splitlines()))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main(executable: str, port: int = 8791) -> None:
    mail_trust(executable)
    home = Path(tempfile.mkdtemp(prefix="thimbleby-smoke-")).resolve()
    probe_program(executable, home)
    env = {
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
        env["BROWSER"] = "true"  # a program that does nothing, so no browser opens, or waits on a terminal
    for name in ("THIMBLEBY_WORKSPACE", "COCKPIT_WORKSPACE"):
        env.pop(name, None)
    workspace, logs = places(env, home, platform.system())
    log = home / "app-output.txt"
    with log.open("wb") as output:
        app = subprocess.Popen([executable], env=env, stdout=output, stderr=output)
    try:
        base = f"http://127.0.0.1:{port}"
        if not wait_ready(
            base + "/api/health", timeout=90, interval=0.5, request_timeout=2, alive=lambda: app.poll() is None
        ):
            problem = (logs / "desktop.log").read_text(encoding="utf-8") if (logs / "desktop.log").exists() else ""
            said = log.read_text(encoding="utf-8")[-2000:]
            raise SystemExit(f"The app did not become ready (exit {app.poll()}).\n{problem}\n{said}")
        if not (workspace / "config").is_dir():
            raise SystemExit(f"The app did not make its workspace at {workspace}")
        if (status := fetch(base + "/")[0]) != 401:
            raise SystemExit(f"The app answered {status} to a visit with no sign-in link; it should refuse")
        token = (workspace / ".thimbleby" / "token").read_text(encoding="utf-8").strip()
        status, page = fetch(f"{base}/?token={token}")
        if status != 200 or "<html" not in page.lower():
            raise SystemExit(f"The screens were not served to the sign-in link (status {status})")
        second = subprocess.run([executable], env=env, timeout=120, capture_output=True, check=False)
        if second.returncode != 0 or app.poll() is not None:
            said = (second.stdout + second.stderr).decode(errors="replace")[-3000:]
            raise SystemExit(
                f"A second start did not just bring the first forward (exit {second.returncode}, first app "
                f"{'running' if app.poll() is None else f'ended with {app.poll()}'}).\n{said}"
            )
        print(f"ok: workspace {workspace}, served on {base}")
        notes = [
            line
            for line in log.read_text(errors="replace", encoding="utf-8").splitlines()
            if line.startswith("launcher[")
        ]
        print("\n".join(notes) or "(the app wrote no launcher notes)")
    except BaseException:
        # Whatever failed, show what the app itself said, so a red run names its cause.
        print(f"--- the app's output ({log}) ---")
        print(log.read_text(errors="replace", encoding="utf-8")[-4000:] if log.exists() else "(none)")
        problem = logs / "desktop.log"
        print(f"--- {problem} ---")
        print(problem.read_text(errors="replace", encoding="utf-8")[-4000:] if problem.exists() else "(none)")
        raise
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(30)
            except subprocess.TimeoutExpired:
                app.kill()
        shutil.rmtree(home, ignore_errors=True)


def without_git(path: str, sep: str, has_git: Callable[[str], bool]) -> str:
    """The search path with every folder that holds a git left out."""
    return sep.join(part for part in path.split(sep) if part and not has_git(part))


def holds_git(folder: str) -> bool:
    return any((Path(folder) / name).is_file() for name in GIT_NAMES)


def git_runs(env: dict[str, str]) -> str | None:
    """Where the git the app would find with `env` is, when it runs; none when there is none or it fails."""
    found = shutil.which("git", path=env.get("PATH", ""))
    if found is None:
        return None
    done = subprocess.run([found, "--version"], env=env, capture_output=True, timeout=60, check=False)
    return found if done.returncode == 0 else None


def failing_git_env(base: dict[str, str], home: Path, system: str) -> tuple[dict[str, str], str]:
    """The environment the app starts with when git can't run, and how git was made to fail."""
    env = dict(base)
    if system == "Windows":
        env["PATH"] = without_git(env.get("PATH", ""), os.pathsep, holds_git)
        how = "no git on the path"
    else:
        env["PATH"] = "/usr/bin:/bin"
        env["DEVELOPER_DIR"] = NO_DEVELOPER_DIR
        how = f"the system's git with its developer folder at {NO_DEVELOPER_DIR}"
        if git_runs(env):
            stand_in = home / "failing-git"
            stand_in.mkdir()
            (stand_in / "git").write_text(FAILING_GIT, encoding="utf-8")
            (stand_in / "git").chmod(0o755)
            env["PATH"] = f"{stand_in}:{env['PATH']}"
            how = "a stand-in git that exits 1, first on the path (the system's still ran)"
    if (found := git_runs(env)) is not None:
        raise SystemExit(f"The check could not make git fail: {found} still runs with the path {env['PATH']}.")
    return env, how


def git_fails_problem(workspace: Path, answered: bool) -> str | None:
    """With git unable to run, the first start must still make a whole workspace (with history off): an app that only
    fails cleanly without git is not good enough for a computer with no developer tools."""
    if not answered:
        left = workspace_problem(workspace, answered)
        return "The app did not start with git unable to run" + (f"; {left}" if left else ".")
    return workspace_problem(workspace, answered)


def workspace_problem(workspace: Path, answered: bool) -> str | None:
    """None when the workspace is whole (settings, a database, and the Personal project in it), or when the app did
    not answer and the folder holds nothing a later start would take for a workspace; else what is wrong."""
    from engine.config import load_config
    from engine.legacy_names import db_file
    from engine.storage import Store

    if not (workspace / "config").is_dir():
        if answered:
            return f"The app answered but made no workspace at {workspace}."
        own = private_dir(workspace).name
        left = sorted(p.name for p in workspace.iterdir() if p.name != own) if workspace.is_dir() else []
        return f"A failed first start left {left} in {workspace}." if left else None
    if not db_file(workspace).is_file():
        return f"The workspace at {workspace} has settings but no database."
    try:
        personal = load_config(workspace / "config", env={}).workspace.project.personal
        store = Store(db_file(workspace))
        try:
            found = bool(personal) and store.read().get("project", personal) is not None
        finally:
            store.close()
    except Exception as err:  # a workspace that can't be read is not whole, whatever the reason
        return f"The workspace at {workspace} can't be read: {err!r}"
    return None if found else f"The workspace at {workspace} has no Personal project."


def start_once(executable: str, env: dict[str, str], port: int, log: Path) -> bool:
    """Start the app, say whether it answered within its time, and end it by its process id."""
    with log.open("ab") as output:
        app = subprocess.Popen([executable], env=env, stdout=output, stderr=output)
    try:
        return wait_ready(
            f"http://127.0.0.1:{port}/api/health",
            timeout=90,
            interval=0.5,
            request_timeout=2,
            alive=lambda: app.poll() is None,
        )
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(30)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait(30)


def git_fails(executable: str, port: int = 8796) -> None:
    home = Path(tempfile.mkdtemp(prefix="thimbleby-no-git-")).resolve()
    base = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "THIMBLEBY__SERVER__PORT": str(port),
    }
    for name in ("THIMBLEBY_WORKSPACE", "COCKPIT_WORKSPACE"):
        base.pop(name, None)
    log = home / "app-output.txt"
    try:
        env, how = failing_git_env(base, home, platform.system())
        print(f"git fails: {how}")
        workspace, logs = places(env, home, platform.system())
        for which in ("first start", "second start"):
            answered = start_once(executable, env, port, log)
            problem = git_fails_problem(workspace, answered)
            if problem:
                print(log.read_text(errors="replace", encoding="utf-8")[-4000:] if log.exists() else "(no output)")
                desktop = logs / "desktop.log"
                print(
                    desktop.read_text(errors="replace", encoding="utf-8")[-4000:]
                    if desktop.exists()
                    else "(no desktop log)"
                )
                raise SystemExit(f"{which}, with {how}: {problem}")
            print(f"{which}: a whole workspace")
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    given = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(given) not in (1, 2) or set(flags) - {"--git-fails"}:
        raise SystemExit(__doc__)
    (git_fails if flags else main)(given[0], *(int(a) for a in given[1:]))
