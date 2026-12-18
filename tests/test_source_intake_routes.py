"""The routes of a newly added source's intake (design 6.32): the one go, the list marked seen with Undo, the preview
and the look further back, what the sources list says about how far back a source was looked, and what the changes
list and Today show. Names come from the fixtures; the AI is the stub."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import reading_lane, source_intake
from tests.test_source_intake import (  # noqa: F401  (the fixture is used by every test here)
    item,
    mail,
    make,
    requests_of,
    stand_in_asks_for_older_mail,
    with_changeset,
)

TOKEN = "intake-token"

pytestmark = pytest.mark.usefixtures("first_window_held")


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def api(tmp_path):
    """A workspace with a mail source of new, middle-aged and old mail and a page, over the amount to confirm."""
    at = now()
    items = [mail("new", 2, now=at), mail("a", 9, now=at), mail("c", 18, now=at), item("page", now=at)]
    ws, cfg, store = make(tmp_path, items, confirm=0.0, price=1000.0)  # a price that rounds to more than nothing
    store.close()
    application = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, application.state.store, ws, cfg


def read(client):
    return client.post("/api/watch/m/read")


def kinds(client, *wanted):
    # The batches that need no decision are Handled's, beside what Today holds.
    lines = [*client.get("/api/today/queue").json(), *client.get("/api/handled/batches").json()]
    return [x for x in lines if x["kind"] in wanted]


def test_the_first_read_shows_the_look_back_date_and_the_choices_on_the_source(api):
    client, store, ws, cfg = api
    before = client.get("/api/watch").json()[0]
    assert before["looked_back_to"] is None and before["look_back_choices"] == []
    assert read(client).status_code == 200
    (shown,) = client.get("/api/watch").json()
    assert shown["looked_back_to"] == (now() - timedelta(days=7)).date().isoformat()
    assert shown["look_back_choices"] == [7, 14]


def test_the_intake_is_one_line_on_today_and_the_changes_list_has_none_of_the_held_requests(api):
    client, store, ws, cfg = api
    read(client)
    (line,) = kinds(client, "intake_go")
    assert (line["group"], line["source"], line["subject"], line["count"], line["days"]) == (
        "decide",
        "m",
        "Inbox",
        2,
        7,
    )
    assert line["estimate_usd"] > 0 and line["unpriced"] == 0
    assert not [c for c in client.get("/api/changes").json() if c["state"] == "needs_you"]


def test_the_go_route_starts_them_all_once(api):
    client, store, ws, cfg = api
    read(client)
    assert client.post("/api/watch/m/intake/go").json() == {"started": 2}
    assert client.post("/api/watch/m/intake/go").json() == {"started": 0}
    assert kinds(client, "intake_go") == []
    started = [r for r in store.read().list("request") if r.data.get("intake") == "m"]
    assert len(started) == 2 and {r.data["state"] for r in started} == {"queued"}
    assert not [c for c in client.get("/api/changes").json() if c["intake"] == "m"], "work in progress is not a row"
    assert client.post("/api/watch/nobody/intake/go").status_code == 404


def test_opening_the_list_marks_it_seen_and_undo_gives_the_line_back(api):
    client, store, ws, cfg = api
    read(client)
    client.post("/api/watch/m/intake/go")
    for r in requests_of(store, intake="m"):
        with_changeset(store, r.id, [("action.add", "applied")])
    (line,) = kinds(client, "intake_review")
    assert (line["group"], line["subject"], line["count"], line["outcome"]) == (
        "review",
        "Inbox",
        2,
        {"actions_added": 2},
    )
    assert kinds(client, "review") == []
    seen = client.post("/api/watch/m/intake/seen").json()
    assert len(seen["requests"]) == 2
    assert kinds(client, "intake_review") == [] and len(kinds(client, "review")) == 2
    assert client.post("/api/watch/m/intake/seen").json() == {"requests": []}
    assert client.post("/api/watch/m/intake/unseen", json=seen).json() == {"restored": 2}
    assert len(kinds(client, "intake_review")) == 1 and kinds(client, "review") == []


def test_the_preview_counts_and_prices_and_the_look_back_takes_in_the_older_mail_and_moves_the_date(api):
    client, store, ws, cfg = api
    read(client)
    before = len(client.get("/api/changes").json())
    preview = client.get("/api/watch/m/look-back", params={"days": 7}).json()
    assert (preview["count"], preview["reaches"], preview["available_from"]) == (1, True, None)
    assert preview["estimate_usd"] > 0 and preview["estimate_max_usd"] >= preview["estimate_usd"]
    assert len(client.get("/api/changes").json()) == before, "the preview writes nothing"
    longer = client.get("/api/watch/m/look-back", params={"days": 14}).json()
    assert longer["count"] == 2 and longer["estimate_usd"] > preview["estimate_usd"]
    # The source holds nothing older than its mail, so the answer doesn't name a later day.
    assert (longer["reaches"], longer["available_from"]) == (True, None)
    asked = client.post("/api/watch/m/look-back", json={"days": 14}).json()
    # The answer returns at once with the choice recorded; nothing was read in the request.
    assert (asked["taken"], asked["stopped"]) == (0, "queued")
    assert source_intake.older_read_waiting(store.read(), "m")["kind"] == "queued"
    assert [x["count"] for x in kinds(client, "intake_go")] == [2], "only the first read's mail waits for the go"
    reading_lane.run_slices(ws, store, cfg, now() + timedelta(seconds=1))  # the worker's lane reads it
    assert source_intake.older_read_waiting(store.read(), "m") is None
    (line,) = kinds(client, "intake_go")
    assert line["count"] == 4, "one line for the source, with what was already waiting"
    (shown,) = client.get("/api/watch").json()
    assert shown["looked_back_to"] == (now() - timedelta(days=7 + 14)).date().isoformat()
    assert client.post("/api/watch/m/intake/go").json() == {"started": 4}


def test_a_choice_that_is_not_in_the_list_and_a_source_with_no_mail_are_refused(api):
    client, store, ws, cfg = api
    read(client)
    assert client.get("/api/watch/m/look-back", params={"days": 10}).status_code == 409
    assert client.post("/api/watch/m/look-back", json={"days": 10}).status_code == 409
    assert client.get("/api/watch/nobody/look-back", params={"days": 7}).status_code == 404
