"""How every outbound secure connection checks the other side's certificate: against the certificates this computer
itself trusts.

On a Mac that is the keychain, on Windows the system's certificate store and elsewhere the system's certificate files,
read through the operating system's own verifier (the `truststore` library). A company that inspects secure connections,
or an antivirus that scans them, adds its certificate there, so the app's connections work wherever the rest of the
computer's do. An installed app never depends on a certificate file the computer that built it happened to have.

A certificate file named by the standard `SSL_CERT_FILE` variable, when it exists, is trusted as well as the computer's
own (as OpenSSL and Python do), never instead of them: that is how a company's own authority, or a test's throwaway one,
is added without touching the computer's store. A variable that names no file changes nothing.

Every connection checks the certificate and the host name; nothing turns that off. AI calls, mail (reading and
sending), the web client, the update look and download and the add-on download all use `trusted()`; a test refuses
any other way of making a client or a context in `engine/` and `api/`.
"""

from __future__ import annotations

import os
import socket
import ssl
from dataclasses import dataclass

import truststore


def context(extra_pem: str | None = None) -> ssl.SSLContext:
    """A new context that checks certificates and host names against this computer's trusted certificates. `extra_pem`
    adds certificates trusted by this context alone, on top of the computer's (a check that makes its own server's
    certificate); everything else uses `trusted()`."""
    made = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    named = os.environ.get("SSL_CERT_FILE", "")
    if named and os.path.isfile(named):
        made.load_verify_locations(cafile=named)
    if extra_pem:
        made.load_verify_locations(cadata=extra_pem)
    return made


def trusted() -> ssl.SSLContext:
    """The context a client checks its connections with: the same trust for every client, and a context of its own for
    each. The system's verifier holds a context for the whole of a handshake, so a server that never finishes one would
    hold up every other connection made with the same context."""
    return context()


def openssl_file_certificates() -> int:
    """How many certificates OpenSSL's own file and folder hold here: what a plain context would have trusted. Zero in
    an installed app on a computer without its builder's Python; printed by a check, never used to connect."""
    return ssl.create_default_context().cert_store_stats()["x509_ca"]


def certificate_problem(err: BaseException) -> ssl.SSLCertVerificationError | None:
    """The certificate check that failed underneath a connection error, found by the exception's type along its chain
    of causes, never by its wording. None when the failure was anything else."""
    seen: set[int] = set()
    current: BaseException | None = err
    while current is not None and id(current) not in seen:
        if isinstance(current, ssl.SSLCertVerificationError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def why(err: ssl.SSLCertVerificationError) -> str:
    """The check's own short reason (an expired, self-signed or wrong-name certificate), without a library's prefix."""
    return str(getattr(err, "verify_message", "") or getattr(err, "reason", "") or err).strip()


@dataclass(frozen=True)
class Checked:
    """What one check of a secure connection found. `outcome`: trusted (the certificate and host name checked out and
    the server spoke), certificate (the check refused it), or unreachable. `said`: the server's first line, or why."""

    outcome: str
    said: str


def check_connection(host: str, port: int, *, extra_pem: str | None = None, timeout: float = 15.0) -> Checked:
    """Open a secure connection the way the app's mail connections do, read the server's greeting and close it. Nothing
    is sent: no sign-in, no command."""
    made = context(extra_pem) if extra_pem else trusted()
    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            made.wrap_socket(raw, server_hostname=host) as secure,
        ):
            greeting = secure.recv(512).decode("utf-8", "replace").strip()
    except OSError as err:
        failed = certificate_problem(err)
        if failed is not None:
            return Checked("certificate", why(failed))
        return Checked("unreachable", str(err))
    return Checked("trusted", greeting.splitlines()[0] if greeting else "")
