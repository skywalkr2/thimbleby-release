"""The AI step for a person who has never made an account (the first-run review's F2, N3, N4): the recommended service
and its alternative come from the catalog's data, the steps carry their links, a key is checked when it is pasted and
before anything is saved (every kind of work, with the exact settings), a failure is said in words that fit the kind of
account, and a new account reads only open material until the person says more."""

from __future__ import annotations

import json
import os

import pytest

from engine.ai import adapters
from engine.ai.smoke import _problem, where_of
from engine.ai.task import AgentIdentity, AiError, AiResult
from engine.config import load_config
from engine.config.schema import ProviderSettings
from engine.setup import known_endpoints
from tests.conftest import connection_answer
from tests.test_setup import COMMON, client, make

#: Made-up addresses are built from this, so no address is written out whole.
WEB = "https" + "://"
PLAIN = "http" + "://"  # an address that protects nothing
HOSTED = [e for e in known_endpoints() if e["needs_key"] and e["base_url"] and not e["local"]]


# ---- the recommendation is data -------------------------------------------------------------------------------------


def test_the_catalog_names_one_recommended_service_and_one_alternative_and_both_take_a_key():
    kinds = known_endpoints()
    recommended = [e for e in kinds if e["recommended"]]
    alternative = [e for e in kinds if e["alternative"]]
    assert len(recommended) == 1 and len(alternative) == 1
    assert recommended[0]["id"] != alternative[0]["id"]
    for pick in (*recommended, *alternative):
        assert pick["needs_key"] and pick["base_url"] and not pick["local"]
        # The numbered steps each have their button: make an account, add credit, make a key.
        assert pick["signup_url"].startswith("https://") and pick["credit_url"].startswith("https://")
        assert pick["key_url"].startswith("https://")


def test_nothing_else_is_marked_and_the_rest_are_offered_under_something_else():
    kinds = known_endpoints()
    marked = {e["id"] for e in kinds if e["recommended"] or e["alternative"]}
    rest = [e for e in kinds if e["id"] not in marked]
    assert rest and not any(e["recommended"] or e["alternative"] for e in rest)
    # Command-line agents, local servers and custom services are all in the rest.
    assert {e["id"] for e in rest if e["adapter"] == "cli-agent"} and {e["id"] for e in rest if e["local"]}


def test_the_two_ways_that_cost_nothing_are_one_service_and_one_on_this_computer_each_with_its_limits(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    free = [k for k in c.get(f"{api}/ai/endpoints").json() if k["free_way"]]
    assert [bool(k["local"]) for k in free] == [False, True]
    hosted, here = free
    # The free tier says its limit and what the service may do with what it gets; the local model says its speed.
    assert "limit" in hosted["free_way"] and "keep what you send" in hosted["free_way"]
    assert "slower" in here["free_way"] and "nothing leaves this computer" in here["free_way"]
    # Each opens with what it needs: a page to make the free key, a page to get the program.
    assert hosted["key_url"].startswith("https://") and here["install_url"].startswith("https://")


def test_the_endpoints_route_carries_the_recommendation_and_the_step_links(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    shown = {k["id"]: k for k in c.get(f"{api}/ai/endpoints").json()}
    for kind in known_endpoints():
        got = shown[kind["id"]]
        assert bool(got["recommended"]) is kind["recommended"] and bool(got["alternative"]) is kind["alternative"]
        assert got["signup_url"] == kind["signup_url"] and got["credit_url"] == kind["credit_url"]


def test_every_kind_on_offer_declares_where_its_data_goes_and_only_local_ones_say_local(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    shown = c.get(f"{api}/ai/endpoints").json()
    assert shown and all(k["data_path"] in ("local", "remote", "unknown") for k in shown)
    for k in shown:
        if k["data_path"] == "local":
            assert k["base_url"].startswith(("http://localhost", "http://127.0.0.1"))
        if k["adapter"] == "cli-agent":
            assert k["data_path"] == "unknown" and k["data_path_detail"] == "program"
        if k["base_url"] and k["data_path"] == "remote":
            assert k["data_path_detail"] in ("network", "service")
    assert {k["id"] for k in shown if k["data_path"] == "local"} <= {k["id"] for k in shown if k["local"]}


# ---- the data question: a new account reads only open material ------------------------------------------------------


@pytest.mark.usefixtures("services_out_of_reach")
def test_a_new_account_reads_only_open_material_until_the_person_allows_more(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = next(e for e in HOSTED)
    fingerprint = c.get(f"{api}/settings").json()["fingerprint"]
    added = c.post(
        f"{api}/ai/accounts",
        json={
            "name": "fresh",
            "adapter": kind["adapter"],
            "endpoint": kind["id"],
            "key": "not-a-real-key",
            "models": {"everyday": "model-a"},
            "fingerprint": fingerprint,
        },
    )
    assert added.status_code == 200, added.text
    assert load_config(ws.config_dir, env={}).ai.providers["fresh"].allowed_data == ["open"]


def test_checking_a_key_never_widens_what_an_account_may_read(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service())
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = HOSTED[0]
    before = (ws.config_dir / "ai.yaml").read_text(encoding="utf-8")
    got = c.post(f"{api}/ai/account-check", json=check_body(kind)).json()
    assert got["ok"] and (ws.config_dir / "ai.yaml").read_text(encoding="utf-8") == before
    assert not (ws.private_dir / "keys").exists()  # nothing is kept before the account is added


# ---- messages that fit the kind of account --------------------------------------------------------------------------


def test_a_hosted_account_never_gets_the_advice_for_a_local_one():
    hosted = ProviderSettings(adapter="a", base_url=f"{WEB}api.example.com/v1")
    local = ProviderSettings(adapter="a", base_url="http://localhost:1234/v1")
    lan = ProviderSettings(adapter="a", base_url="http://192.168.1.20:8000/v1")
    program = ProviderSettings(adapter="b")
    assert [where_of(s) for s in (hosted, local, lan, program)] == ["hosted", "local", "local", "program"]
    down = AiError("provider_down", "[Errno 61] Connection refused")
    said = _problem(down, "hosted")
    assert "internet connection" in said and "start it" not in said and "address" not in said
    assert "start it if it runs on this computer" in _problem(down, "local")
    assert "internet connection" in _problem(AiError("offline", "no route"), "hosted")
    assert "Errno" not in said


def test_listing_models_says_the_same_things_by_kind(tmp_path, monkeypatch):
    from engine.setup import list_models

    def refuse(self, *a, **k):
        raise AiError("provider_down", "refused")

    monkeypatch.setattr(adapters.ADAPTERS[COMMON], "list_models", refuse)
    hosted = HOSTED[0]
    local = next(e for e in known_endpoints() if e["local"])
    _, said_hosted = list_models(hosted, hosted["base_url"], "k")
    _, said_local = list_models(local, local["base_url"], None)
    assert "internet connection" in said_hosted and "start it" not in said_hosted
    assert "start it if it runs on this computer" in said_local


# ---- the check on paste ---------------------------------------------------------------------------------------------


def a_working_service(fail: AiError | None = None, seen: list | None = None):
    """The common adapter with a fake service behind it: it answers every kind of work the way a working account does,
    or fails with the error given."""
    base = adapters.ADAPTERS[COMMON]

    class Fake(base):
        def __init__(self, settings, secret=None):
            self.settings, self.secret = settings, secret

        def run(self, task, model):
            if seen is not None:
                seen.append((task.kind, model, task.temperature, task.max_output, self.secret))
            if fail is not None:
                raise fail
            return AiResult(text=connection_answer(task), model_served=model, seconds=0.0)

        def list_models(self):
            return {}

    return Fake


def check_body(kind, **over):
    body = {
        "endpoint": kind["id"],
        "key": "not-a-real-key",
        "models": {"everyday": "model-a", "harder": "model-b"},
        "use": {"routine": "everyday", "deep": "harder"},
    }
    return {**body, **over}


def test_a_pasted_key_is_checked_for_every_kind_of_work_with_the_exact_settings_before_it_is_saved(
    tmp_path, monkeypatch
):
    seen: list = []
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service(seen=seen))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    kind = HOSTED[0]
    got = c.post(f"{api}/ai/account-check", json=check_body(kind)).json()
    assert got["ok"] is True and got["reason"] == "works"
    tiers = list(cfg.ai.tiers)
    assert len(tiers) >= 2
    asked = {(k, model, temperature, limit) for k, model, temperature, limit, _ in seen}
    # Every kind of work that runs on each tier is tried with the temperature and output limit it will use there, on the
    # model that tier would use: the harder model for the harder tier, the everyday one for the rest.
    for tier_name in tiers:
        model = "model-b" if tier_name == "deep" else "model-a"
        for task_name, settings in cfg.ai.tasks.items():
            if settings.tier == tier_name:
                assert (task_name, model, settings.temperature, settings.max_output) in asked
    assert {secret for *_, secret in seen} == {"not-a-real-key"}


def test_a_key_the_service_refuses_says_so_in_words_that_fit_a_hosted_service(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service(AiError("auth", '{"error": {"message": "bad"}}')))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json=check_body(HOSTED[0])).json()
    assert got["ok"] is False and got["reason"] == "key_refused"
    assert "key" in got["message"] and "wasn't recognized" in got["message"]
    assert "bad" not in got["message"]  # the service's own words aren't the explanation


def test_an_account_with_no_credit_says_so(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service(AiError("quota", "insufficient_quota")))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json=check_body(HOSTED[0])).json()
    assert got["ok"] is False and got["reason"] == "no_credit"
    assert "credit" in got["message"]


@pytest.mark.parametrize("kind_of_failure", ["provider_down", "offline", "timeout"])
def test_a_service_that_cant_be_reached_says_to_check_the_internet(tmp_path, monkeypatch, kind_of_failure):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service(AiError(kind_of_failure, "[Errno 61] refused")))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json=check_body(HOSTED[0])).json()
    assert got["ok"] is False and got["reason"] == "unreachable"
    assert "internet" in got["message"] and "start it" not in got["message"] and "Errno" not in got["message"]


def test_a_service_on_this_computer_gets_its_own_advice(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service(AiError("provider_down", "refused")))
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    local = next(e for e in known_endpoints() if e["local"] and e["adapter"] == COMMON)
    got = c.post(f"{api}/ai/account-check", json={"endpoint": local["id"], "models": {"everyday": "m"}}).json()
    assert got["reason"] == "unreachable" and "start it if it runs on this computer" in got["message"]


def test_a_missing_key_is_asked_for_not_called_refused(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service())
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json={"endpoint": HOSTED[0]["id"], "models": {"everyday": "m"}}).json()
    assert got["ok"] is False and got["reason"] == "key_missing"


def test_a_key_account_says_the_service_does_not_name_whose_account_it_is(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service())
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json=check_body(HOSTED[0])).json()
    assert got["identity"] is None and got["identity_unknown"]
    assert "key" in got["identity_unknown"]


def test_an_agents_check_finds_the_sign_in_it_runs_as():
    from engine.ai import key_check

    class Agent:
        def __init__(self, settings, secret=None):
            pass

        def run(self, task, model):
            return AiResult(text=connection_answer(task), model_served=model, seconds=0.0)

        def identity(self):
            return AgentIdentity("sam@example.com", "from the program's own status")

        def lockdown_test(self, model):
            return []

    cfg = load_config(make_cfg_dir(), env={})
    settings = ProviderSettings(adapter="agent-x", models={"everyday": "m"})
    got = key_check.check_account(cfg, os.environ, settings, None, adapter_factory=lambda name, s, secret: Agent(s))
    assert got.ok and got.identity == "sam@example.com" and got.identity_unknown is None


def test_an_agent_whose_sign_in_cant_be_told_says_so_in_plain_words():
    from engine.ai import key_check
    from engine.ai.task import IdentityUnknown

    class Agent:
        def __init__(self, settings, secret=None):
            pass

        def run(self, task, model):
            return AiResult(text=connection_answer(task), model_served=model, seconds=0.0)

        def identity(self):
            return IdentityUnknown("the program doesn't say")

        def lockdown_test(self, model):
            return []

    cfg = load_config(make_cfg_dir(), env={})
    settings = ProviderSettings(adapter="agent-x", models={"everyday": "m"})
    got = key_check.check_account(cfg, os.environ, settings, None, adapter_factory=lambda name, s, secret: Agent(s))
    assert got.ok and got.identity is None and "the program doesn't say" in got.identity_unknown


def make_cfg_dir():
    from tests.conftest import DEMO_B

    return DEMO_B / "config"


def test_the_route_is_refused_for_a_kind_that_does_not_exist(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    assert (
        c.post(f"{api}/ai/account-check", json={"endpoint": "no-such-kind", "models": {"everyday": "m"}}).status_code
        == 400
    )


def test_the_result_is_json_the_screen_can_read(tmp_path, monkeypatch):
    monkeypatch.setitem(adapters.ADAPTERS, COMMON, a_working_service())
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    got = c.post(f"{api}/ai/account-check", json=check_body(HOSTED[0]))
    assert set(got.json()) == {
        "ok",
        "reason",
        "message",
        "identity",
        "identity_unknown",
        "model",
        "next_model",
        "program_note",
    }
    json.dumps(got.json())


# ---- a service the person gives an address for: what is wrong with it is said -----------------------------------


def test_a_typed_address_that_is_not_a_web_address_is_said_so_before_the_service_is_asked(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    asked = []

    def reached(*args, **kwargs):  # pragma: no cover - must not run
        asked.append(args)
        raise AssertionError("the service was asked")

    for bad in ("my service", "ftp://host.example.com/v1", "not-a-url", "http://"):
        got = c.post(f"{api}/ai/models", json={"endpoint": "other", "base_url": bad})
        assert got.status_code == 200 and got.json()["problem"].startswith("That isn't a web address"), bad
        checked = c.post(
            f"{api}/ai/account-check",
            json={"endpoint": "other", "base_url": bad, "models": {"everyday": "m"}, "use": {"routine": "everyday"}},
        )
        assert checked.json()["ok"] is False and checked.json()["message"].startswith("That isn't a web address"), bad
    assert asked == []


def test_a_typed_address_that_can_t_be_reached_names_its_host_and_a_known_services_words_stay_as_they_were():
    from engine import setup

    other = next(e for e in known_endpoints() if e["id"] == "other")
    said = setup.list_problem(other, "provider_down", f"{WEB}models.example.com:8080/v1/chat")
    assert said.startswith("Couldn't reach models.example.com.") and "8080" not in said and "/v1" not in said
    hosted = HOSTED[0]
    assert (
        setup.list_problem(hosted, "provider_down", hosted["base_url"]) == setup.HOSTED_LIST_PROBLEMS["provider_down"]
    )
    assert setup.address_problem(f"{WEB}models.example.com/v1") is None
    assert setup.address_problem("http://localhost:11434/v1") is None


def test_the_catalog_gives_the_generic_service_a_short_name_and_a_server_on_this_computer_a_page_to_get_it_from():
    kinds = {e["id"]: e for e in known_endpoints()}
    assert len(kinds["other"]["name"]) <= 20 and "common chat format" not in kinds["other"]["name"]
    for entry in kinds.values():
        assert "common chat format" not in entry["note"] and "Test also checks" not in entry["note"]
        if entry["local"]:
            assert entry["install_url"].startswith("https://")


# ---- an address that isn't protected (S-1489) ----


def _added(c, api, address, **more):
    kind = next(e for e in known_endpoints() if e["id"] == "other")
    return c.post(
        f"{api}/ai/accounts",
        json={
            "name": "mine",
            "adapter": kind["adapter"],
            "endpoint": "other",
            "base_url": address,
            "key": "a-made-up-key",
            "models": {"everyday": "m"},
            "fingerprint": c.get(f"{api}/settings").json()["fingerprint"],
            **more,
        },
    )


def _checks(c, api, address, **more):
    asked = {"endpoint": "other", "base_url": address, "key": "a-made-up-key", **more}
    listed = c.post(f"{api}/ai/models", json=asked).json()
    tried = c.post(
        f"{api}/ai/account-check", json={**asked, "models": {"everyday": "m"}, "use": {"routine": "everyday"}}
    ).json()
    return listed, tried


@pytest.mark.parametrize(
    ("address", "far"),
    [
        (f"{WEB}models.example.com/v1", None),
        ("http://localhost:1234/v1", None),
        ("http://127.0.0.1:1234/v1", None),
        ("http://[::1]:1234/v1", None),
        (f"{PLAIN}box.localhost/v1", None),
        ("http://192.168.1.20:8000/v1", "network"),
        ("http://100.64.0.9/v1", "network"),
        ("http://[fd00::2]/v1", "network"),
        ("http://model-host:8080/v1", "network"),
        (f"{PLAIN}box.local/v1", "network"),
        ("HTTP://BOX.LAN/v1", "network"),
        (f"{PLAIN}models.example.com/v1", "service"),
        ("http://8.8.8.8/v1", "service"),
        (f"{PLAIN}localhost.example.com/v1", "service"),
        (f"{PLAIN}127.0.0.1@models.example.com/v1", "service"),
        ("", None),
    ],
)
def test_how_far_an_address_carries_a_key_unprotected(address, far):
    from engine.ai.data_path import unprotected

    assert unprotected(address) == far


def test_a_plain_address_on_the_internet_is_refused_wherever_it_is_typed_and_nothing_is_sent(tmp_path, services_answer):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    before = (ws.config_dir / "ai.yaml").read_text(encoding="utf-8")
    for accepted in ({}, {"accept_unencrypted": True}):
        listed, tried = _checks(c, api, f"{PLAIN}models.example.com/v1", **accepted)
        assert "Use the service's https:// address" in listed["problem"] and listed["models"] == []
        assert tried["ok"] is False and "https:// address" in tried["message"]
        refused = _added(c, api, f"{PLAIN}models.example.com/v1", **accepted)
        assert refused.status_code == 400 and "https:// address" in refused.json()["detail"]
    saved = c.post(
        f"{api}/settings",
        json={
            "changes": {
                "ai.providers.typed": {
                    "adapter": COMMON,
                    "base_url": f"{PLAIN}models.example.com/v1",
                    "models": {"everyday": "m"},
                }
            },
            "reset": [],
            "fingerprint": c.get(f"{api}/settings").json()["fingerprint"],
        },
    )
    assert saved.status_code == 400 and "https:// address" in saved.json()["detail"]
    assert services_answer.asked == [] and (ws.config_dir / "ai.yaml").read_text(encoding="utf-8") == before
    assert not (ws.private_dir / "keys").exists()


def test_a_plain_address_on_the_persons_own_network_works_once_they_accept_it(tmp_path, monkeypatch):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    reached = []
    from engine import setup

    monkeypatch.setattr(setup, "list_models_kind", lambda kind, url, key: reached.append(url) or ([], None, None))
    address = "http://192.168.1.20:8000/v1"
    listed = c.post(f"{api}/ai/models", json={"endpoint": "other", "base_url": address}).json()
    assert listed["problem_kind"] == "own_network" and "anyone on your network" in listed["problem"] and not reached
    tried = c.post(
        f"{api}/ai/account-check", json={"endpoint": "other", "base_url": address, "models": {"everyday": "m"}}
    ).json()
    assert tried["ok"] is False and tried["reason"] == "own_network"
    refused = _added(c, api, address)
    assert refused.status_code == 400 and refused.headers["X-Cockpit-Needs"] == "accept-unencrypted"
    yes = {"endpoint": "other", "base_url": address, "accept_unencrypted": True}
    assert c.post(f"{api}/ai/models", json=yes).json()["problem"] is None and reached == [address]
    done = _added(c, api, address, accept_unencrypted=True)
    assert done.status_code == 200, done.text
    assert load_config(ws.config_dir, env={}).ai.providers["mine"].accepted_unencrypted is True
    (row,) = [a for a in c.get(f"{api}/ai/accounts").json() if a["name"] == "mine"]
    assert row["unprotected"] is None


def test_an_account_that_already_has_a_plain_address_keeps_working_and_its_row_says_so(tmp_path, services_answer):
    from engine.config.yaml_edit import set_key

    ws, cfg, store = make(tmp_path)
    path = ws.config_dir / "ai.yaml"
    text = path.read_text(encoding="utf-8")
    for name, address in (("far", f"{PLAIN}models.example.com/v1"), ("near", "http://192.168.1.20:8000/v1")):
        account = {"adapter": COMMON, "base_url": address, "models": {"everyday": "m"}}
        text = set_key(text, ["providers", name], account)
    path.write_text(text, encoding="utf-8")
    c, api = client(ws, load_config(ws.config_dir, env={}), store)

    def rows():
        return {a["name"]: a["unprotected"] for a in c.get(f"{api}/ai/accounts").json()}

    assert rows()["far"] == "service" and rows()["near"] == "network"

    def fingerprint():
        return c.get(f"{api}/settings").json()["fingerprint"]

    # Any other change to it is saved, and taking it away can be undone.
    renamed = c.post(f"{api}/ai/accounts/far", json={"label": "Far one", "fingerprint": fingerprint()})
    assert renamed.status_code == 200, renamed.text
    removed = c.post(f"{api}/ai/accounts/far/remove", json={"fingerprint": fingerprint()}).json()
    undo = {x["key"]: x["before"] for x in removed["changes"]}
    back = c.post(f"{api}/settings", json={"changes": undo, "reset": [], "fingerprint": fingerprint()})
    assert back.status_code == 200, back.text
    # Accepting the one on their own network ends its line; the one on the internet can't be accepted away.
    accept = {f"ai.providers.{n}.accepted_unencrypted": True for n in ("near", "far")}
    took = c.post(f"{api}/settings", json={"changes": accept, "reset": [], "fingerprint": fingerprint()})
    assert took.status_code == 200, took.text
    assert rows()["near"] is None and rows()["far"] == "service"
