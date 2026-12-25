"""The person can stop a read of older mail they started: what was taken in stays, the read waiting to carry on is
cleared and the older mail's requests that have not started are withdrawn, with Undo. A turned-off source is read no
further, and a request still waiting its turn can be dismissed (S-1545). Names come from the fixtures; the AI is the
stub."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import mail_headers, reading_lane, source_intake
from tests.test_source_intake import (  # noqa: F401  (the fixture is used by every test here)
    item,
    mail,
    make,
    requests_of,
    stand_in_asks_for_older_mail,
)

TOKEN = "stop-older-token"

pytestmark = pytest.mark.usefixtures("first_window_held")


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def api(tmp_path):
    """A mail source with mail of this week, of the week before and of the week before that."""
    at = now()
    items = [mail("new", 2, now=at), mail("a", 9, now=at), mail("c", 18, now=at), item("page", now=at)]
    ws, cfg, store = make(tmp_path, items, confirm=0.0, price=1000.0)
    store.close()
    application = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(application, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, application.state.store, ws, cfg


def older_requests(store) -> list:
    return [r for r in requests_of(store, intake="m") if r.data.get("scope") != source_intake.FIRST_WINDOW]


def test_stopping_clears_older_read_and_withdraws_the_sources_queued_intake_requests_and_undo_puts_them_back(api):
    client, store, ws, cfg = api
    client.post("/api/watch/m/read")
    client.post("/api/watch/m/look-back", json={"days": 7})
    reading_lane.run_slices(ws, store, cfg, now() + timedelta(seconds=1))
    taken = older_requests(store)
    assert taken and all(source_intake._unstarted(r.data) for r in taken), "the week before waits its turn"
    first = {r.id for r in requests_of(store, intake="m")} - {r.id for r in taken}
    client.post("/api/watch/m/look-back", json={"days": 14})
    assert source_intake.older_read_waiting(store.read(), "m") is not None

    stopped = client.post("/api/watch/m/older-read/stop")
    assert stopped.status_code == 200 and stopped.json() == {"stopped": True, "requests": len(taken)}
    assert source_intake.older_read_waiting(store.read(), "m") is None, "older_read is cleared"
    view = store.read()
    assert all(view.get("request", r.id).data["dismissed"] for r in taken), "its queued requests are withdrawn"
    assert not any(view.get("request", i).data.get("dismissed") for i in first), "the first window's mail is not"
    assert {s.data["key"] for s in view.find("snapshot", {"source": "m"})} >= {"a"}, "what was read stays"
    assert reading_lane.run_slices(ws, store, cfg, now() + timedelta(minutes=1)) == ([], False), "nothing more is read"

    undone = client.post("/api/watch/m/older-read/stop/undo")
    assert undone.status_code == 200 and undone.json() == {"stopped": False, "requests": len(taken)}
    view = store.read()
    assert source_intake.older_read_waiting(view, "m") is not None, "the read waits to carry on again"
    assert all(not view.get("request", r.id).data.get("dismissed") for r in taken)
    assert all(view.get("request", r.id).data["state"] == r.data["state"] for r in taken)


def test_stopping_when_nothing_older_is_being_read_changes_nothing(api):
    client, store, ws, cfg = api
    client.post("/api/watch/m/read")
    assert client.post("/api/watch/m/older-read/stop").json() == {"stopped": False, "requests": 0}
    assert client.post("/api/watch/nobody/older-read/stop").status_code == 404


def test_a_stop_while_a_slice_is_being_read_is_kept_when_the_slice_ends(api, monkeypatch):
    client, store, ws, cfg = api
    client.post("/api/watch/m/read")
    client.post("/api/watch/m/look-back", json={"days": 14})
    real = source_intake._take

    def stopped_meanwhile(*args, **kwargs):
        made = real(*args, **kwargs)
        source_intake.stop_older_read(store, "m", now())  # the person stops it while the slice is in hand
        return made

    monkeypatch.setattr(source_intake, "_take", stopped_meanwhile)
    reading_lane.run_slices(ws, store, cfg, now() + timedelta(seconds=1))
    assert source_intake.older_read_waiting(store.read(), "m") is None, "the slice does not set the read going again"
    assert all(r.data.get("dismissed") for r in older_requests(store)), "what the slice made is withdrawn too"


def test_a_turned_off_source_is_not_read_further_and_is_read_again_when_turned_back_on(api):
    client, store, ws, cfg = api
    client.post("/api/watch/m/read")
    client.post("/api/watch/m/look-back", json={"days": 14})
    mail_headers._set_sweep(
        store, "m", mail_headers._sweep_state(cfg, now().date() - timedelta(days=30), now().date(), 10, 10, now())
    )
    off = copy.deepcopy(cfg)
    off.watch.sources[0].enabled = False
    later = now() + timedelta(seconds=1)
    assert source_intake.older_read_due(store.read(), off, later) == []
    assert mail_headers.sweep_due(store.read(), off, later) == []
    assert source_intake.continue_older_read(ws, store, off, "m", later, force=True) is None
    assert reading_lane.run_slices(ws, store, off, later) == ([], False)
    assert source_intake.older_read_waiting(store.read(), "m")["kind"] == "queued", "it is held, not dropped"
    assert source_intake.older_read_due(store.read(), cfg, later) == ["m"], "turned back on, it carries on"


def test_a_queued_request_can_be_dismissed_and_undismissed(api):
    client, store, ws, cfg = api
    client.post("/api/watch/m/read")
    client.post("/api/watch/m/intake/go")
    (queued, *_) = [r for r in requests_of(store, intake="m") if r.data["state"] == "queued"]
    done = client.post(f"/api/requests/{queued.id}/dismiss", json={"read_version": queued.version})
    assert done.status_code == 200
    after = store.read().get("request", queued.id).data
    assert (after["state"], after["dismissed"], after["dismissed_from"]) == ("done", True, "queued")
    back = client.post(f"/api/requests/{queued.id}/undismiss", json={"read_version": done.json()["version"]})
    assert back.status_code == 200 and store.read().get("request", queued.id).data["state"] == "queued"
