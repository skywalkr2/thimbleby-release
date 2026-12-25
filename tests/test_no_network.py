"""No test reaches the network (S-1810): the socket guard in `tests/conftest.py` refuses a connection to any host but
this computer, naming the host, and lets loopback through, since the test servers and the browser use it."""

import socket

import httpx
import pytest

from tests.conftest import REACHED, RealNetworkRefused


def test_a_connection_to_another_host_is_refused_naming_it_and_the_test_is_told():
    with pytest.raises(RealNetworkRefused, match=r"api\.example\.com:443"):
        socket.create_connection(("api.example.com", 443), timeout=1)
    with pytest.raises(RealNetworkRefused, match=r"192\.0\.2\.7:443"):
        socket.socket().connect(("192.0.2.7", 443))
    # A client that would take the refusal for "offline" is refused too, and the attempt is still on the record that
    # fails the test at its end.
    with pytest.raises(httpx.ConnectError):
        httpx.get("https" + "://api.example.com/v1/models", timeout=1)
    assert REACHED == ["api.example.com:443", "192.0.2.7:443", "api.example.com:443"]
    REACHED.clear()  # this test made them on purpose


def test_loopback_is_allowed():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        for host in ("127.0.0.1", "localhost"):
            with socket.create_connection((host, port), timeout=1):
                pass
    assert REACHED == []


def test_no_proxy_is_named_for_the_run():
    import os

    assert not [v for v in ("http_proxy", "https_proxy", "all_proxy", "HTTPS_PROXY", "HTTP_PROXY") if os.environ.get(v)]
