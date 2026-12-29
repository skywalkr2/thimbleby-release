"""The public tracking page of a parcel's carrier (design 7.7, "Deliveries").

The carriers the app knows are a shipped list (`engine/defaults/public_services/delivery_carriers.yaml`): each has the
words of its name as a mail writes it and its public tracking page, with the tracking number's place marked. A
workspace adds carriers of its own (`ui.today.delivery_carriers_extra`, an entry with a shipped id replacing it), and
an add-on may ship its own list (`provides.delivery_carriers`). A delivery whose carrier is in the list gets a link to
that page; the tracking number is only ever inside that address, never shown as text. Nothing here names a carrier:
the names are the file's."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from engine.yaml_load import load_yaml

CARRIERS_FILE = Path(__file__).parent / "defaults" / "public_services" / "delivery_carriers.yaml"
NUMBER = "{number}"
_WORDS = re.compile(r"[^\W_]+")


def shipped() -> list[Any]:
    """The app's own list of carriers."""
    from engine.config.schema import CarrierPage

    data = load_yaml(CARRIERS_FILE.read_text(encoding="utf-8")) or {}
    return [CarrierPage.model_validate(entry) for entry in data.get("carriers", [])]


def known(cfg: Any, added: Any = ()) -> list[Any]:
    """Every carrier with a tracking page: the shipped ones, then those running add-ons ship (`added`; one with a
    shipped id is ignored), then the workspace's own; a workspace entry with the id of an earlier one replaces it in
    place."""
    base = shipped()
    taken = {c.id for c in base}
    base += [c for c in added if c.id not in taken]
    own = {c.id: c for c in cfg.ui.today.delivery_carriers_extra}
    return [*(own.pop(c.id, c) for c in base), *own.values()]


def host_of(page: str) -> str:
    """The host of a carrier's page address (written without its https:// start)."""
    return page.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].lower()


def hosts(cfg: Any, added: Any = ()) -> list[str]:
    """The hosts of every known carrier's tracking page: the only places the arrival-day lookup may reach."""
    return sorted({host_of(entry.page) for entry in known(cfg, added) if entry.page})


def _words(text: str) -> set[str]:
    return {w.casefold() for w in _WORDS.findall(text)}


def page_for(cfg: Any, carrier: str | None, tracking: str | None, added: Any = ()) -> str | None:
    """The carrier's tracking page for this parcel, or None when the carrier is unknown or there is no number. The
    number is written in one run, whatever spaces the mail puts in it, and made safe for a web address. `added` are
    the carriers running add-ons ship."""
    number = "".join((tracking or "").split())
    if not carrier or not number:
        return None
    spoken = _words(carrier)
    for entry in known(cfg, added):
        wanted = {w.casefold() for w in entry.words if w.strip()}
        if entry.page and wanted and wanted <= spoken:
            return "https://" + entry.page.replace(NUMBER, quote(number, safe=""))
    return None


def same_carrier(cfg: Any, one: str | None, other: str | None, added: Any = ()) -> bool:
    """Whether two ways of writing a carrier mean one: the same words, or names of one known carrier ("UPS" and
    "United Parcel Service")."""
    if not one or not other:
        return not one and not other
    if _words(one) == _words(other):
        return True

    def named(carrier: str) -> str | None:
        spoken = _words(carrier)
        for entry in known(cfg, added):
            wanted = {w.casefold() for w in entry.words if w.strip()}
            if wanted and wanted <= spoken:
                return (entry.name.strip() or " ".join(entry.words)).casefold()
        return None

    found = named(one)
    return found is not None and found == named(other)


def carrier_for_number(cfg: Any, tracking: str | None, added: Any = ()) -> str | None:
    """The carrier a tracking number belongs to, worked out from the number's shape alone (each carrier's `number`
    pattern): its name as a delivery writes it, or None when no carrier's pattern fits or two different carriers' do."""
    number = "".join((tracking or "").split())
    if not number:
        return None
    found: dict[str, str] = {}
    for entry in known(cfg, added):
        if not entry.number or not entry.page:
            continue
        try:
            fits = re.fullmatch(entry.number, number, re.IGNORECASE) is not None
        except re.error:
            continue
        if fits:
            name = entry.name.strip() or " ".join(w.title() for w in entry.words)
            found[name.casefold()] = name
    return next(iter(found.values())) if len(found) == 1 else None


def carrier_names(cfg: Any, added: Any = ()) -> list[str]:
    """The carriers a person can pick for a delivery: each known carrier's name once, in the list's order (a carrier
    with several entries for its long and short names is one)."""
    names: dict[str, str] = {}
    for entry in known(cfg, added):
        if not entry.page:
            continue
        name = entry.name.strip() or " ".join(w.title() for w in entry.words)
        if name:
            names.setdefault(name.casefold(), name)
    return list(names.values())
