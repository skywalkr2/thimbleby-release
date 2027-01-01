"""A row for the person's own change gives the screen the thing's name and the fields that changed (S-3156)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.app import create_app
from tests.test_ask_first import base, env, mail, read  # noqa: F401 - the fixtures


def test_the_persons_own_change_names_the_thing_and_the_fields_it_changed(env):  # noqa: F811
    ws, cfg, store = env
    (item,) = read(env, mail("The spring booking"))
    client = TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"})
    found = store.read().get("action", item)
    body = {"kind": "action", "id": item, "fields": {"due": "2026-12-24"}, "read_version": found.version}
    assert client.post("/api/records/edit", json=body).status_code == 200
    row = next(c for c in client.get("/api/changes").json() if c.get("own"))
    (step,) = row["changeset"]["ops"]
    assert step["title"] == found.data["text"] and step["meta"]["fields"] == ["due"]
    assert "screen" not in row["title"]["topic"]
