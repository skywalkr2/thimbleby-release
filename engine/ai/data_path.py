"""Where what an AI account reads goes (design 6.16): one rule for every screen that says whether data leaves.

Three paths. `local`: the model runs on this computer, which only an address on this computer shows (loopback or
`localhost`). `remote`: the data goes to another computer, on the person's network or to a service. `unknown`: a program
or app, or an address not yet given, where nothing declares where its model runs. A path is never read from a vendor's
name: a catalog entry may declare it with `data_path`, and otherwise the address decides."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

LOCAL = "local"
REMOTE = "remote"
UNKNOWN = "unknown"
PATHS = (LOCAL, REMOTE, UNKNOWN)

#: Detail of a path: a remote one goes to the person's own `network` or to a `service`; an unknown one is a `program`
#: whose model isn't declared, or an `address` the person has yet to give.
NETWORK = "network"
SERVICE = "service"
PROGRAM = "program"
ADDRESS = "address"


@dataclass(frozen=True)
class DataPath:
    path: str
    detail: str | None = None
    host: str = ""

    @property
    def leaves(self) -> bool:
        """Whether reading may send material away from this computer: anything not verified local."""
        return self.path != LOCAL


def of_address(address: str | None) -> DataPath:
    """The path an address gives: this computer's own addresses are local, a private network's are remote on the
    person's network, any other is remote at a service; none given is unknown."""
    if not address:
        return DataPath(UNKNOWN, ADDRESS)
    host = (urlsplit(address).hostname or "").lower()
    if not host:
        return DataPath(UNKNOWN, ADDRESS)
    if host == "localhost" or host.endswith(".localhost"):
        return DataPath(LOCAL, None, host)
    if host.endswith(".local"):
        return DataPath(REMOTE, NETWORK, host)
    try:
        found = ipaddress.ip_address(host)
    except ValueError:
        return DataPath(REMOTE, SERVICE, host)
    if found.is_loopback:
        return DataPath(LOCAL, None, host)
    if found.is_private or found.is_link_local:
        return DataPath(REMOTE, NETWORK, host)
    return DataPath(REMOTE, SERVICE, host)


#: Endings of names only a person's own network answers to.
OWN_NETWORK_NAMES = (".lan", ".internal", ".home.arpa")


def unprotected(address: str | None) -> str | None:
    """How far what is sent to an address travels without encryption: `network` for a plain `http` address on the
    person's own network, `service` for one anywhere else, None for `https`, for this computer and for no address."""
    if not address or urlsplit(address.strip()).scheme.lower() != "http":
        return None
    path = of_address(address.strip().lower())
    host = path.host.rstrip(".")
    if path.path == LOCAL or host == "localhost" or not host:
        return None
    if path.detail == NETWORK:
        return NETWORK
    try:
        own = not ipaddress.ip_address(host).is_global
    except ValueError:
        own = "." not in host or host.endswith(OWN_NETWORK_NAMES)
    return NETWORK if own else SERVICE


def _declared(entry: Any) -> str | None:
    value = (entry or {}).get("data_path") if isinstance(entry, dict) else None
    return value if value in PATHS else None


def of_entry(entry: dict[str, Any] | None, address: str | None = None) -> DataPath:
    """The path of an account made from a catalog kind, at `address` or the kind's own. An address decides; with none,
    the kind's `data_path` declaration does, and a program or an address-to-come with none is unknown."""
    given = address if address is not None else (entry or {}).get("base_url")
    if given:
        found = of_address(given)
        return found  # an address decides; a kind's own declaration never makes a far address local
    declared = _declared(entry)
    program = bool(entry) and (entry.get("adapter") == "cli-agent" or bool(entry.get("program")))
    if declared:
        return DataPath(declared, PROGRAM if declared == UNKNOWN and program else None)
    return DataPath(UNKNOWN, PROGRAM if program else ADDRESS)


def of_account(settings: Any) -> DataPath:
    """The path of a configured account: its address, else its kind's declaration, else unknown."""
    address = getattr(settings, "base_url", None)
    if address:
        return of_address(address)
    kind = getattr(settings, "kind", None)
    if kind:
        from engine.setup import known_endpoints

        entry = next((e for e in known_endpoints() if e["id"] == kind), None)
        if entry is not None:
            return of_entry(entry, "")
    return DataPath(UNKNOWN, PROGRAM)
