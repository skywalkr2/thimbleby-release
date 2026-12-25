"""How a call to an AI service that got no usable answer is read (design 6.16): a certificate this computer doesn't
trust is named as one and never waits for a network that is there (S-1736), every AI call checks certificates against
the computer's own trusted ones (S-1736), and an odd Retry-After is read safely (S-1744)."""

from __future__ import annotations

import contextlib
import datetime
import socket
import ssl
import sys
import threading
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest

from engine.ai.adapters import ADAPTERS, GENERIC_ADAPTER
from engine.ai.task import CERTIFICATE_ADVICE, CERTIFICATE_PLAIN, AiError

HOSTED = "https" + "://models.example.com/v1"
#: The adapter for any endpoint that takes the common chat format, and the module that holds its shared helpers.
COMMON = ADAPTERS[GENERIC_ADAPTER]
COMMON_MODULE = sys.modules[COMMON.__module__]
MAX_RETRY_AFTER_SECONDS = COMMON_MODULE.MAX_RETRY_AFTER_SECONDS
_retry_after = COMMON_MODULE._retry_after
transport_error = COMMON_MODULE.transport_error
#: The adapter that reads a service's own billing report, which opens a second client of its own.
REPORTING = next(cls for cls in ADAPTERS.values() if hasattr(cls, "cost_report"))
REPORT_HOST = sys.modules[REPORTING.__module__].REPORT_HOST


def _verify_failed() -> httpx.ConnectError:
    """A connection error as the client raises it when the certificate check fails: the check's own error is its
    cause, under the transport library's error."""
    check = ssl.SSLCertVerificationError(1, "certificate verify failed")
    check.verify_message = "self-signed certificate in certificate chain"
    middle = ConnectionError("the transport's own error")
    middle.__cause__ = check
    outer = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
    outer.__cause__ = middle
    return outer


def test_a_certificate_failure_is_its_own_kind_found_by_type_and_never_offline():
    found = transport_error(_verify_failed(), HOSTED)
    assert found.kind == "certificate" and not found.sent
    assert "self-signed" in found.detail
    # The wording alone is never read: a connection error that only says so, with no certificate check under it, is
    # still the lost connection it is.
    assert transport_error(httpx.ConnectError("certificate verify failed"), HOSTED).kind == "offline"


@pytest.fixture
def untrusted_server(tmp_path):
    """A server on this computer whose certificate is signed by itself, so no trust store holds it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(5)

    def serve():
        try:
            connection, _ = listener.accept()
        except OSError:
            return
        with connection, contextlib.suppress(OSError):  # the client refuses the handshake
            context.wrap_socket(connection, server_side=True)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield f"https://localhost:{listener.getsockname()[1]}/v1"
    listener.close()
    thread.join(5)


def test_a_service_whose_certificate_this_computer_does_not_trust_is_named_by_the_adapter(untrusted_server):
    """The real chain of errors from a real refused handshake (on this computer, no outside request), through the
    adapter's own client, which checks against the computer's trusted certificates."""
    settings = SimpleNamespace(base_url=untrusted_server, timeout_seconds=5, json_mode=False)
    adapter = COMMON(settings, "k")
    with pytest.raises(httpx.TransportError) as failed:
        adapter._client.get("/models")
    assert transport_error(failed.value, untrusted_server).kind == "certificate"


def test_every_ai_client_checks_certificates_against_the_computers_own(monkeypatch):
    seen: list[object] = []
    real = httpx.Client

    def client(*args, **kwargs):
        seen.append(kwargs.get("verify"))
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    settings = SimpleNamespace(base_url=HOSTED, timeout_seconds=5, json_mode=False, thinking_room=0)
    COMMON(settings, "k")
    own = SimpleNamespace(base_url=f"https://{REPORT_HOST}", timeout_seconds=5)
    reporting = REPORTING(own, "k", billing_secret="b")
    reporting._billing()
    import truststore

    assert len(seen) == 3 and all(isinstance(v, truststore.SSLContext) for v in seen)
    assert len({id(v) for v in seen}) == 3  # each its own, so a server that stalls holds up no other


def test_a_certificate_failure_says_what_it_is_and_what_to_do_wherever_it_is_shown():
    from engine.ai.key_check import _failure
    from engine.ai.smoke import SmokeResult, _problem
    from engine.dispatcher import RETRIED, _ai_failure, failure_in_words
    from engine.setup import LIST_PROBLEMS

    err = AiError("certificate", "the service's certificate isn't trusted by this computer: self-signed", sent=False)
    for words in (_ai_failure(err), _problem(err, "hosted"), LIST_PROBLEMS["certificate"]):
        assert CERTIFICATE_PLAIN in words and CERTIFICATE_ADVICE in words
        assert "internet" not in words and "self-signed" not in words
    assert failure_in_words(err) == CERTIFICATE_PLAIN
    reason, words = _failure(SmokeResult("routine", "a", True, False, "", error_kind="certificate"), "hosted")
    assert CERTIFICATE_PLAIN in words and reason != "unreachable"
    assert "certificate" not in RETRIED  # never tried again and again as if the network were down


def answer(value: str | None) -> httpx.Response:
    return httpx.Response(429, headers={"retry-after": value} if value is not None else {})


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("30", 30.0),
        ("0", 0.0),
        ("-5", 0.0),
        ("1e30", MAX_RETRY_AFTER_SECONDS),
        ("inf", None),
        ("-inf", None),
        ("nan", None),
        ("soon", None),
        ("", None),
        (None, None),
    ],
)
def test_a_retry_after_is_a_finite_number_kept_between_zero_and_one_day(value, seconds):
    assert _retry_after(answer(value)) == seconds


def test_a_retry_after_given_as_a_date_is_the_wait_until_then():
    now = datetime.datetime(2026, 10, 21, 7, 0, tzinfo=datetime.UTC)
    later = format_datetime(now + datetime.timedelta(minutes=28), usegmt=True)
    assert _retry_after(answer(later), now) == pytest.approx(28 * 60)
    earlier = format_datetime(now - datetime.timedelta(hours=1), usegmt=True)
    assert _retry_after(answer(earlier), now) == 0.0
    far = format_datetime(now + datetime.timedelta(days=30), usegmt=True)
    assert _retry_after(answer(far), now) == MAX_RETRY_AFTER_SECONDS


@pytest.mark.parametrize("value", ["inf", "1e30", "-1", "nan", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_an_odd_retry_after_ends_in_a_classified_limit_never_an_unhandled_error(value):
    """The router turns the wait into a pause and a sleep: any value the reader gives keeps both working."""
    settings = SimpleNamespace(base_url=HOSTED, timeout_seconds=5, json_mode=False)
    adapter = COMMON(settings, "k", transport=httpx.MockTransport(lambda request: answer(value)))
    from engine.ai.task import AiTask

    with pytest.raises(AiError) as limited:
        adapter.run(AiTask("notes", "Do it.", "Reference.", "Input.", {}), "m")
    wait = limited.value.retry_after
    assert limited.value.kind == "rate_limited"
    assert wait is None or 0 <= wait <= MAX_RETRY_AFTER_SECONDS
    datetime.timedelta(seconds=wait or 0)  # the router's pause: never an overflow
