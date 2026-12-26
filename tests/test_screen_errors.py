"""An error in the screens leaves a line in the app's log (S-1846): its kind and its place in the code, nothing that was
on the screen, and few lines however often it happens."""

import pytest

from engine import screen_errors
from tests.test_app_log import logged, read  # noqa: F401
from tests.test_problems import KEY, api, home, person  # noqa: F401

PLACE = {"file": "Schedule-Ab12_x.js", "line": 3, "column": 4567}
OUTER = {"file": "index-9f.js", "line": 1, "column": 88}


def error(**over):
    return {"way": "screen", "kind": "TypeError", "code": None, "places": [PLACE, OUTER], **over}


def lines(ws):
    return [x for x in read(ws).splitlines() if "engine.screen_errors" in x]


def test_a_screen_that_could_not_be_drawn_leaves_its_kind_and_place_in_the_log(logged):  # noqa: F811
    client, ws = logged
    assert client.post("/api/screen-errors", json=error()).status_code == 200
    (line,) = lines(ws)
    assert "WARNING" in line  # kept at the level a new workspace has
    assert line.endswith("TypeError at Schedule-Ab12_x.js:3:4567 < index-9f.js:1:88")
    client.post("/api/screen-errors", json=error(way="part", kind="Error", code=31))
    assert "Error (React 31) at " in lines(ws)[1]


def test_nothing_that_could_be_on_the_screen_is_taken(logged):  # noqa: F811
    client, ws = logged
    client.post("/api/screen-errors", json=error())
    name = person()["full_name"]
    for sent in (
        error(message=f"Can't read {name}"),
        error(kind=name),
        error(way=KEY),
        error(places=[{**PLACE, "file": f"{name}.js"}]),
        error(places=[{**PLACE, "file": f"../{KEY}"}]),
        error(places=[{**PLACE, "said": name}]),
        error(places=[PLACE] * 7),
    ):
        assert client.post("/api/screen-errors", json=sent).status_code == 422
    assert len(lines(ws)) == 1
    assert name not in read(ws) and KEY not in read(ws)


def test_a_screen_that_fails_in_a_loop_writes_few_lines(logged):  # noqa: F811
    client, ws = logged
    for _ in range(50):
        client.post("/api/screen-errors", json=error())
    assert len(lines(ws)) == 1
    for n in range(1, 60):
        client.post("/api/screen-errors", json=error(places=[{**PLACE, "line": n}]))
    assert len(lines(ws)) == screen_errors.MOST


@pytest.mark.parametrize("later, written", [(screen_errors.WINDOW - 1, False), (screen_errors.WINDOW, True)])
def test_the_same_error_is_written_again_after_the_window(later, written):
    now = [0.0]
    seen = screen_errors.ScreenErrors(clock=lambda: now[0])
    assert seen.note("page", "TypeError", None, [("a.js", 1, 2)])
    now[0] = later
    assert seen.note("page", "TypeError", None, [("a.js", 1, 2)]) is written
