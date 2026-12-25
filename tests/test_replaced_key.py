"""A replaced key is tried at its service at once: one that doesn't work is refused with why, and the account keeps the
key it had until a new one works (S-1435)."""

import pytest

from engine.ai.checked import is_checked
from engine.ai.pauses import held_refused, hold_refused
from engine.config import load_config
from engine.setup import known_endpoints
from tests.test_setup import client, make


@pytest.fixture
def saved(tmp_path, services_answer):
    """A workspace with one account doing both kinds of work on two models, on its first key."""
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = next(k for k in known_endpoints() if k["needs_key"] and k["base_url"])
    added = c.post(
        f"{api}/ai/accounts",
        json={
            "name": "mine",
            "adapter": kind["adapter"],
            "endpoint": kind["id"],
            "base_url": kind["base_url"],
            "key": "first-key",
            "models": {"everyday": "a-model", "harder": "b-model"},
            "use": {"routine": "everyday", "deep": "harder"},
            "fingerprint": c.get(f"{api}/settings").json()["fingerprint"],
        },
    )
    assert added.status_code == 200, added.text

    def replace(key, **more):
        fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
        return c.post(f"{api}/ai/accounts/mine", json={"key": key, "fingerprint": fingerprint, **more})

    return ws, c, api, services_answer, replace


def kept(ws):
    provider = load_config(ws.config_dir, env={}).ai.providers["mine"]
    keys = sorted(p.name for p in (ws.private_dir / "keys").iterdir())
    from engine.secrets import resolve_secret

    return resolve_secret(provider.auth), keys


def test_a_new_key_that_works_is_checked_on_each_model_it_will_use_and_the_row_says_so(saved):
    ws, c, api, services, replace = saved
    done = replace("second-key")
    assert done.status_code == 200, done.text
    assert {asked for asked in services.asked} == {("second-key", "a-model"), ("second-key", "b-model")}
    assert kept(ws)[0] == "second-key"
    cfg = load_config(ws.config_dir, env={})
    assert is_checked(ws, cfg, "mine/everyday", "routine") and is_checked(ws, cfg, "mine/harder", "deep")
    (row,) = [a for a in c.get(f"{api}/ai/accounts").json() if a["name"] == "mine"]
    assert sorted(row["checked_for"]) == ["deep", "routine"] and row["readiness"]["state"] == "ready"


@pytest.mark.parametrize(
    ("failure", "why"),
    [("auth", "wasn't recognized"), ("quota", "no credit left"), ("offline", "Couldn't reach the service")],
)
def test_a_key_that_does_not_work_is_refused_with_why_and_the_old_one_stays(saved, failure, why):
    ws, _, _, services, replace = saved
    before = (ws.config_dir / "ai.yaml").read_text(encoding="utf-8")
    services.refused["mistyped"] = failure
    refused = replace("mistyped")
    assert refused.status_code == 400
    assert why in refused.json()["detail"] and "keeps the key it had" in refused.json()["detail"]
    assert "mistyped" not in refused.text
    assert (ws.config_dir / "ai.yaml").read_text(encoding="utf-8") == before and kept(ws) == ("first-key", ["mine"])
    # The next one, typed right, takes its place.
    assert replace("second-key").status_code == 200 and kept(ws)[0] == "second-key"


def test_a_key_that_is_taken_is_saved_though_a_model_fails_for_another_reason(saved):
    ws, c, api, services, replace = saved
    services.refused["second-key"] = "unsupported"
    done = replace("second-key")
    assert done.status_code == 200, done.text
    assert kept(ws)[0] == "second-key"
    (row,) = [a for a in c.get(f"{api}/ai/accounts").json() if a["name"] == "mine"]
    assert sorted(row["check_failed_for"]) == ["deep", "routine"]


def test_an_account_held_because_its_key_was_refused_goes_on_once_a_new_key_works(saved):
    ws, _, _, _, replace = saved
    hold_refused(ws.private_dir, "mine", "auth")
    assert "mine" in held_refused(ws.private_dir)
    assert replace("second-key").status_code == 200
    assert "mine" not in held_refused(ws.private_dir)


def test_a_form_opened_on_older_settings_is_refused_before_anything_is_sent(saved):
    _, c, api, services, _ = saved
    stale = c.post(f"{api}/ai/accounts/mine", json={"key": "second-key", "fingerprint": "older"})
    assert stale.status_code == 409 and services.asked == []
