"""A call that waits on something outside the app says so, on the server and in the page, so it has the long wait."""

from __future__ import annotations

import re

import pytest

from tests.route_reach import ROOT, Reach, routes

#: A call in the page's API client: how long it may wait (`call` and `send` the short wait, `slow` and `slowSend` the
#: long one), its method and its path.
CALL = re.compile(
    r"\b(call|send|slow|slowSend)<(?:[^<>()]|<[^<>]*>)*>\(\s*"
    r'"(GET|POST|PUT|DELETE)",\s*("[^"]*"|`(?:[^`$]|\$\{(?:[^{}`]|\{[^{}]*\}|`[^`]*`)*\})*`)'
)


@pytest.fixture(scope="module")
def known() -> dict[tuple[str, str], tuple[bool, bool]]:
    return routes(Reach())


def _path(written: str) -> str:
    """The path a call names, each part it fills in as `{}` and its query left out."""
    path = re.sub(r"\$\{\w+ \?.*$", "", written[1:-1])
    path = re.sub(r"\$\{\w+\}$", "", path) if re.search(r"[^/]\$\{\w+\}$", path) else path
    path = re.sub(r"\$\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", "{}", path)
    return path.split("?")[0].strip("/")


def test_a_route_that_waits_on_something_outside_is_marked_so(known):
    unmarked = [route for route, (outside, marked) in known.items() if outside and not marked]
    assert not unmarked, f"mark each with @waits_outside below its route decorator: {unmarked}"
    # The search finds what it is for: a mailbox, an AI service and a file reader.
    for route in (("POST", "acts/{}/send"), ("POST", "ai/test"), ("POST", "records/{}/{}/conversation/attach")):
        assert known[route] == (True, True), route


def test_the_page_gives_every_such_call_the_long_wait(known):
    source = (ROOT / "web/src/lib/api.ts").read_text("utf-8")
    made = [(how, method, _path(path)) for how, method, path in CALL.findall(source)]
    assert len(made) > 300, "the calls are written another way now, so this finds too few of them"
    waits = {route for route, (_, marked) in known.items() if marked}
    short = [f"{method} {path}" for how, method, path in made if how in ("call", "send") and (method, path) in waits]
    assert not short, f"make each with slow() or slowSend() in web/src/lib/api.ts: {short}"
    # A call written in a way this can't read would go unseen: every one marked is found, but the two never made.
    unseen = waits - {(method, path) for _, method, path in made}
    assert unseen == {("GET", "sign-ins/callback"), ("POST", "handin/file")}
