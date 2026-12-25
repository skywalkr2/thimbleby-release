"""Every outbound secure connection checks certificates against this computer's own trust (`engine/tls.py`, S-1873):
mail reading and sending, the web client, the update download and look, and the add-on download. A certificate this
computer doesn't trust is named as one, never as a lost network, and no certificate file of the computer that built the
app is ever needed. The servers here run on this computer only; their certificates are made by the test and trusted by
one context of the test alone."""

from __future__ import annotations

import ast
import socket
import ssl
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine import app_update, pack_install, tls
from engine.connectors import ConnectorError
from engine.connectors.mailbox import MailboxSettings, _open
from engine.net import WebClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "desktop" / "build_support"))
from smoke_frozen import GREETING, imap_talk, tls_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS = "https" + "://downloads.example.com"


@pytest.fixture
def no_certificate_file(monkeypatch, tmp_path):
    """OpenSSL's own certificate file and folder are out of reach, as on a computer without the builder's Python."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "no-such-file.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "no-such-folder"))
    if sys.platform != "win32":  # there Python reads the computer's own store beside them
        assert ssl.create_default_context().cert_store_stats()["x509_ca"] == 0


def _trusting(monkeypatch, authority: str) -> None:
    """The computer's trust, with the test's authority added for this test only."""
    import engine.net

    made = tls.context(authority)
    monkeypatch.setattr(tls, "trusted", lambda: made)
    monkeypatch.setattr(engine.net, "trusted", lambda: made)


def _mailbox(port: int) -> MailboxSettings:
    return MailboxSettings(host="localhost", port=port, user="someone", password="env:TLS_TEST_PASSWORD")


def test_a_mailbox_signs_in_with_the_computers_trust_when_no_certificate_file_is_found(
    tmp_path, monkeypatch, no_certificate_file
):
    """The installed app's case: OpenSSL's file is missing, and the mail connection still checks the server's
    certificate (here one the test's authority signed, trusted as the computer's own would be) and signs in."""
    monkeypatch.setenv("TLS_TEST_PASSWORD", "app-password")
    with tls_server(tmp_path, imap_talk) as (port, authority):
        _trusting(monkeypatch, authority)
        server = _open(_mailbox(port))
        server.logout()


def test_a_mail_server_whose_certificate_isnt_trusted_is_a_certificate_problem_never_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("TLS_TEST_PASSWORD", "app-password")
    with tls_server(tmp_path, imap_talk) as (port, _), pytest.raises(ConnectorError) as failed:
        _open(_mailbox(port))
    assert failed.value.kind == "certificate"
    assert "security certificate" in failed.value.detail and "reach" not in failed.value.detail


def test_an_outgoing_server_whose_certificate_isnt_trusted_is_refused_with_what_to_do(tmp_path):
    from engine.channels import ChannelFailed
    from engine.channels_mailbox import MailboxChannel, _Stop

    def talk(secure: socket.socket) -> None:
        secure.sendall(b"250 localhost\r\n")

    with tls_server(tmp_path, talk, starttls=True) as (port, _):
        settings = MailboxSettings(
            host="localhost", smtp_host="localhost", smtp_port=port, user="someone", password="env:TLS_TEST_PASSWORD"
        )
        channel = MailboxChannel(lambda account: settings, list, lambda: None)
        with pytest.raises(_Stop) as stopped:
            channel._submit(settings, "app-password", "someone@localhost", ["other@localhost"], b"Subject: x\r\n\r\nx")
    answer = stopped.value.answer
    assert isinstance(answer, ChannelFailed) and answer.kind == "refused"
    assert "security certificate" in answer.reason and "antivirus" in answer.reason


def test_the_web_client_names_an_untrusted_certificate_and_trusts_what_the_computer_trusts(
    tmp_path, monkeypatch, no_certificate_file
):
    def talk(secure: socket.socket) -> None:
        secure.recv(4096)
        secure.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")

    with tls_server(tmp_path, talk) as (port, authority):
        with pytest.raises(ConnectorError) as failed:
            WebClient(["localhost"]).get(f"https://localhost:{port}/")
        assert failed.value.kind == "certificate"
        _trusting(monkeypatch, authority)
        assert WebClient(["localhost"]).get(f"https://localhost:{port}/").text == "ok"


def test_a_server_that_never_finishes_its_handshake_holds_up_no_other_connection(tmp_path, monkeypatch):
    """A mail server that takes the connection and says nothing: a web address asked meanwhile answers while the mailbox
    still waits."""

    def talk(secure: socket.socket) -> None:
        secure.recv(4096)
        secure.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")

    monkeypatch.setenv("TLS_TEST_PASSWORD", "app-password")
    ended: list[BaseException] = []

    def sign_in(port: int) -> None:
        try:
            _open(_mailbox(port))
        except ConnectorError as err:
            ended.append(err)

    with socket.create_server(("127.0.0.1", 0)) as silent, tls_server(tmp_path, talk) as (port, authority):
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "authority.pem"))
        (tmp_path / "authority.pem").write_text(authority, encoding="utf-8")
        waiting = threading.Thread(target=sign_in, args=(silent.getsockname()[1],))
        waiting.start()
        held, _ = silent.accept()
        with held:
            assert held.recv(1)  # its handshake has begun, and gets no answer
            assert WebClient(["localhost"]).get(f"https://localhost:{port}/").text == "ok"
            assert waiting.is_alive() and not ended
        waiting.join(30)
    assert ended and not waiting.is_alive()


def _refused_by_certificate(*args, **kwargs):
    check = ssl.SSLCertVerificationError(1, "certificate verify failed")
    check.verify_message = "self-signed certificate in certificate chain"
    try:
        raise check
    except ssl.SSLError as err:
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]") from err


def test_an_update_download_with_an_untrusted_certificate_says_so_never_offline(tmp_path):
    client = SimpleNamespace(stream=_refused_by_certificate, close=lambda: None)
    with pytest.raises(app_update.UpdateFailed) as failed:
        app_update.download(DOWNLOADS + "/Thimbleby-0.2.0-macos-arm64.dmg", "0" * 64, tmp_path, "Darwin", client=client)
    assert failed.value.kind == "certificate" and "self-signed" in failed.value.detail


def test_an_add_on_download_with_an_untrusted_certificate_says_what_to_do(tmp_path):
    client = SimpleNamespace(stream=_refused_by_certificate, close=lambda: None)
    with pytest.raises(pack_install.InstallError) as failed:
        pack_install.download(DOWNLOADS + "/addon.whl", "0" * 64, client=client)
    assert "security certificate" in str(failed.value) and "check the connection" not in str(failed.value)


def test_the_check_the_installed_app_runs_reads_a_greeting_only_over_a_trusted_connection(
    tmp_path, no_certificate_file
):
    with tls_server(tmp_path, imap_talk) as (port, authority):
        refused = tls.check_connection("localhost", port, timeout=10)
        assert refused.outcome == "certificate"
        found = tls.check_connection("localhost", port, extra_pem=authority, timeout=10)
    assert found == tls.Checked("trusted", GREETING.decode().strip())


def test_every_outbound_secure_connection_in_the_core_uses_the_one_trust_helper():
    """A new web client or secure context in `engine/`, `api/` or `plugins/` checks certificates with `engine.tls`: an
    httpx client passes `verify=trusted()`, and no other module makes an SSL context of its own."""
    found: list[str] = []
    for path in sorted(p for part in ("engine", "api", "plugins") for p in (ROOT / part).rglob("*.py")):
        if path == ROOT / "engine" / "tls.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            called = ast.unparse(node.func)
            where = f"{path.relative_to(ROOT).as_posix()}:{node.lineno}"
            if called in ("httpx.get", "httpx.post", "httpx.request", "httpx.stream", "httpx.HTTPTransport", "urlopen"):
                found.append(f"{where} {called}( with no way to check it as every other connection is")
            if called in ("httpx.Client", "httpx.AsyncClient"):
                verify = next((k.value for k in node.keywords if k.arg == "verify"), None)
                if verify is None or ast.unparse(verify) != "trusted()":
                    found.append(f"{where} {called}( without verify=trusted()")
            if called.endswith(("create_default_context", "SSLContext", "_create_unverified_context")):
                found.append(f"{where} {called}(")
            if called.endswith(("IMAP4_SSL", "SMTP_SSL", "starttls")) and not any(
                k.arg in ("ssl_context", "context") for k in node.keywords
            ):
                found.append(f"{where} {called}( with no context, so OpenSSL's own file would be used")
    assert found == []


def test_a_certificate_problem_is_said_with_what_to_do_where_a_connection_is_tried_and_where_it_is_read():
    """Adding a mailbox or a link names the certificate in the sheet's words, and a source that stops on one says what
    to do, never that the computer is offline."""
    from engine import source_trial, watch

    err = ConnectorError("certificate", "this computer doesn't trust the service's security certificate")
    for shape in ("mailbox", "link"):
        said = source_trial._from_error(shape, err, "imap.example.com", "host").text
        assert "security certificate of imap.example.com" in said and "online" not in said
    assert "antivirus" in watch.advice_for("certificate")
    assert "security certificate" in watch.advice_sentence("sources.what.certificate")
