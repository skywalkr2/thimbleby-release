"""One rule says where what an account reads goes: this computer, another computer or not known (design 6.16)."""

from engine.ai.data_path import of_account, of_address, of_entry
from engine.config.schema import ProviderSettings

SCHEME = "http" + "://"
HOST = "api.example.com"


def _account(**kw):
    return ProviderSettings(adapter="a", **kw)


def test_only_an_address_on_this_computer_is_local():
    assert of_address("http://localhost:11434/v1").path == "local"
    assert of_address("http://127.0.0.1:1234/v1").path == "local"
    assert of_address("http://[::1]:1234/v1").path == "local"
    assert not of_address("http://localhost:1234").leaves


def test_a_private_network_address_is_remote_on_the_network_and_never_local():
    for host in ("192.168.1.20:8000", "10.0.0.5", "box.local:8000"):
        address = f"{SCHEME}{host}/v1"
        found = of_address(address)
        assert (found.path, found.detail) == ("remote", "network") and found.leaves


def test_a_hosted_address_is_remote_at_a_service_with_its_host():
    found = of_address(f"https://{HOST}/v1")
    assert (found.path, found.detail, found.host) == ("remote", "service", HOST) and found.leaves


def test_a_program_with_no_declaration_is_unknown_and_leaves():
    found = of_account(_account())
    assert (found.path, found.detail) == ("unknown", "program") and found.leaves
    kind = {"id": "x", "adapter": "cli-agent", "program": "x", "base_url": ""}
    assert of_entry(kind).path == "unknown"


def test_a_kind_may_declare_where_its_program_runs_and_an_address_still_decides():
    assert (
        of_entry({"id": "x", "adapter": "cli-agent", "program": "x", "base_url": "", "data_path": "local"}).path
        == "local"
    )
    far = {"id": "y", "adapter": "a", "base_url": "http://192.168.1.9/v1", "local": True, "data_path": "local"}
    assert of_entry(far).path == "remote"
    near = {"id": "z", "adapter": "a", "base_url": "http://localhost:1234/v1", "local": True}
    assert of_entry(near).path == "local"


def test_a_kind_that_asks_for_an_address_is_unknown_until_it_is_given():
    found = of_entry({"id": "other", "adapter": "a", "base_url": ""})
    assert (found.path, found.detail) == ("unknown", "address")
