"""Packs people can add (design 3.11): catalog feeds read on request, and what each listed pack adds, reaches and keeps,
written from its manifest rather than its own description, with its typical AI jobs priced on the workspace's own
accounts.

A feed is one index file (YAML or JSON) at an https address. Everything in it is untrusted: text stays text, links are
https only, and nothing in it becomes a rule, a setting or an instruction. An entry that doesn't fit the format is
left out with a note; the rest of the feed still shows.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from engine.catalog_signature import verify
from engine.config import Config
from engine.connectors import READS_WORDS, reads
from engine.shipped import is_shipped_catalog
from engine.state_file import write_whole
from engine.yaml_load import load_yaml

#: The largest feed read, in bytes.
MAX_FEED_BYTES = 2_000_000
#: The largest signature file read, in bytes.
MAX_SIGNATURE_BYTES = 4_096
CACHE_FILE = "pack-catalog.json"
LEVELS = ("open", "internal", "restricted")


class Price(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: Literal["free", "one_time", "subscription", "see_publisher"] = "see_publisher"
    amount: float | None = Field(None, ge=0)
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    period: Literal["month", "year"] | None = None
    note: str = Field("", max_length=200)


class AiJob(BaseModel):
    """One typical piece of AI work the pack does, sized so the app can price it."""

    model_config = ConfigDict(extra="ignore")

    label: str = Field(min_length=1, max_length=80)
    input_tokens: int = Field(ge=0, le=2_000_000)
    output_tokens: int = Field(ge=0, le=200_000)
    role: Literal["write", "check", "research"] = "write"
    data_level: Literal["open", "internal", "restricted"] = "internal"


class Library(BaseModel):
    """One wheel of a library a pack needs besides its own: the package's name and version, the platform tag of this
    build (`any` for pure Python, else a wheel platform tag such as `win_amd64` or `macosx_11_0_arm64`), the https
    address of the wheel and its SHA-256, which the download must match. A library with builds for several platforms
    has one entry for each; install takes the one that fits the computer."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=100)
    version: str = Field(min_length=1, max_length=50)
    platform: str = Field("any", pattern=r"^[A-Za-z0-9_.]+$", max_length=80)
    url: str = Field(max_length=1000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("url")
    @classmethod
    def _wheel(cls, value: str) -> str:
        from packaging.utils import InvalidWheelFilename, parse_wheel_filename

        if not (value.startswith("https://") and urlsplit(value).hostname):
            raise ValueError("a library is an https address")
        try:
            parse_wheel_filename(urlsplit(value).path.rsplit("/", 1)[-1])
        except InvalidWheelFilename:
            raise ValueError("a library is a built wheel (.whl), never source") from None
        return value

    @model_validator(mode="after")
    def _agrees_with_its_file(self) -> Library:
        from packaging.utils import canonicalize_name, parse_wheel_filename

        name, version, _, tags = parse_wheel_filename(urlsplit(self.url).path.rsplit("/", 1)[-1])
        if canonicalize_name(name) != canonicalize_name(self.name) or str(version) != self.version:
            raise ValueError(f"library {self.name} {self.version} doesn't match the wheel it names")
        if self.platform not in {t.platform for t in tags}:
            raise ValueError(f"library {self.name} says platform {self.platform}, which its wheel isn't built for")
        return self


class Release(BaseModel):
    """Where a pack's release file is, so the app can install it: an https address of its own wheel of pure Python,
    and its SHA-256 checksum, which the download must match. `libraries` lists every other wheel the pack needs (its
    dependencies and theirs), each with its SHA-256, a platform tag and its address; install installs exactly those and
    never fetches from a package index."""

    model_config = ConfigDict(extra="ignore")

    url: str = Field(max_length=1000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    libraries: list[Library] = Field(default_factory=list, max_length=100)

    @field_validator("url")
    @classmethod
    def _https(cls, value: str) -> str:
        if not (value.startswith("https://") and urlsplit(value).hostname):
            raise ValueError("a release is an https address")
        return value

    @model_validator(mode="after")
    def _one_build_each(self) -> Release:
        from packaging.utils import canonicalize_name

        seen: set[tuple[str, str]] = set()
        for library in self.libraries:
            key = (str(canonicalize_name(library.name)), library.platform)
            if key in seen:
                raise ValueError(f"library {library.name} is listed twice for platform {library.platform}")
            seen.add(key)
        for name in {k[0] for k in seen}:
            versions = {lib.version for lib in self.libraries if canonicalize_name(lib.name) == name}
            if len(versions) > 1:
                raise ValueError(f"library {name} is listed at more than one version")
        return self


class Entry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,40}$")
    name: str = Field(min_length=1, max_length=80)
    summary: str = Field("", max_length=300)
    publisher: str = Field("", max_length=80)
    maintainers: bool = False
    updated: str = Field("", max_length=40)
    version: str = Field("", max_length=40)
    plugin_api: str = Field("", max_length=40)
    price: Price = Field(default_factory=Price)
    homepage: str | None = Field(None, max_length=500)
    install: str = Field("", max_length=500)
    ai_jobs: list[AiJob] = Field(default_factory=list, max_length=20)
    provides: dict[str, Any] = Field(default_factory=dict)
    requires: dict[str, Any] = Field(default_factory=dict)
    release: Release | None = None

    @field_validator("homepage")
    @classmethod
    def _https(cls, value: str | None) -> str | None:
        if value is not None and not (value.startswith("https://") and urlsplit(value).hostname):
            raise ValueError("a homepage is an https address")
        return value


@dataclass
class Feed:
    url: str
    entries: list[Entry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None
    read_at: float | None = None
    #: The feed's signature verified against a trusted key.
    signed: bool = False
    #: The person marked the feed as their own and it carries no signature: each entry says so.
    unsigned_own: bool = False


@dataclass(frozen=True)
class Trust:
    """What a feed may be accepted with: the keys that can sign it, and whether the person marked it as their own."""

    keys: tuple[str, ...] = ()
    own: bool = False


def trust_for(cfg: Config, product: dict[str, Any]) -> Any:
    """For each feed address, its `Trust`: the key this build ships for the product's own catalog, or the keys the
    person added and whether they marked that address as their own. With no key shipped, a copy run from source reads
    the product's catalog as unsigned, shown with the warning; a built app (one with a build number) refuses it."""
    from engine import build_info

    settings = cfg.workspace.plugins.catalog
    shipped_key = product.get("pack_catalog_key")
    shipped_keys = (shipped_key.strip(),) if isinstance(shipped_key, str) and shipped_key.strip() else ()

    def trust(url: str) -> Trust:
        if is_shipped_catalog(url, product):
            return Trust(shipped_keys, own=not shipped_keys and build_info.stamp()[0] is None)
        return Trust(tuple(settings.keys), url in settings.own_feeds)

    return trust


def feed_urls(cfg: Config, product: dict[str, Any]) -> list[str]:
    """The feeds this workspace reads: the one this build came with (unless switched off), then its own."""
    settings = cfg.workspace.plugins.catalog
    if not settings.enabled:
        return []
    shipped = product.get("pack_catalog") if settings.shipped_feed else None
    urls = [shipped] if isinstance(shipped, str) and shipped.startswith("https://") else []
    # A saved feed at a former shipped address is read at the current one; the person's settings are left as they are.
    current = product.get("pack_catalog")
    saved = [current if isinstance(current, str) and is_shipped_catalog(u, product) else u for u in settings.feeds]
    return [*urls, *dict.fromkeys(u for u in saved if u not in urls)]


def parse(url: str, text: str) -> Feed:
    """A feed's entries; entries that don't fit are left out with a note."""
    feed = Feed(url)
    try:
        data = load_yaml(text)
    except yaml.YAMLError:
        feed.error = "it isn't a catalog file"
        return feed
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("packs"), list):
        feed.error = "it isn't a catalog file this version of the app reads"
        return feed
    seen: set[str] = set()
    for i, raw in enumerate(data["packs"][:200]):
        try:
            entry = Entry.model_validate(raw)
        except ValidationError as err:
            feed.notes.append(f"entry {i + 1} was left out: {err.errors()[0]['msg']}")
            continue
        if entry.id in seen:
            feed.notes.append(f"{entry.id} is listed twice; the first is shown")
            continue
        seen.add(entry.id)
        feed.entries.append(entry)
    return feed


def _read_cache(path: Any) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


#: What a catalog that couldn't be read says went wrong, in words, by the kind of failure (never the address or the
#: service's own text, which only the person who runs the catalog needs).
_UNREAD_WORDS = {
    "auth": "it asked for a sign-in",
    "no_access": "the address didn't let the app in",
    "not_found": "nothing is at that address",
    "outage": "the site isn't answering",
    "offline": "there is no internet connection",
    "certificate": "this computer doesn't trust the site's security certificate",
}


#: The note on a kept copy shown because a newer copy was refused.
REFUSED_NOTE = (
    "a newer copy couldn't be checked, so the copy kept earlier is shown; the app tries again in a few minutes"
)


#: How long a catalog that couldn't be reached is left alone before it is asked again, in seconds: the screens that show
#: add-ons each ask for the list, and none of them waits out a network that just didn't answer. Refresh asks at once.
UNREACHED_RETRY_SECONDS = 60
#: The catalogs that couldn't be reached, by kept file and address: when, and the kind of failure. Not kept on disk.
_unreached: dict[tuple[str, str], tuple[float, str]] = {}


#: How soon the app itself asks again, in seconds, for a catalog it has no copy of yet and couldn't reach when it
#: started (a network that comes up a moment later): each wait in turn, then once every `UNREACHED_RETRY_SECONDS`.
UNREACHED_FIRST_WAITS = (5, 10, 20, 40)


def missing(urls: list[str], cache_dir: Any) -> bool:
    """Whether a listed catalog that couldn't be reached has no kept copy, so what it lists is on no screen."""
    path = cache_dir / CACHE_FILE
    kept = _read_cache(path)
    return any(url not in kept and (str(path), url) in _unreached for url in urls)


def _why_unread(kind: str) -> str:
    return _UNREAD_WORDS.get(kind, "the site didn't answer in a way the app could use")


def _unread_line(kind: str) -> str:
    """The reason a catalog has no copy, said once: the word for the state (Offline) and the reason."""
    why = _why_unread(kind)
    return f"Offline: {why}" if kind == "offline" else why[:1].upper() + why[1:]


def _vet(feed: Feed, content: bytes, signature: str | None, trust: Trust) -> Feed:
    """The feed as the app may use it: entries kept when its signature verifies (or it is unsigned and the person's
    own); otherwise no entries and the reason in words."""
    if signature is not None:
        if verify(content, signature, list(trust.keys)):
            feed.signed = True
            return feed
        why = (
            "its signature doesn't match a key the app trusts, so nothing from it is used"
            if trust.keys
            else "the app has no key to check its signature with, so nothing from it is used"
        )
    elif trust.own:
        feed.unsigned_own = True
        return feed
    else:
        why = "it isn't signed, so nothing from it is used"
    return Feed(feed.url, error=why[:1].upper() + why[1:], read_at=feed.read_at)


def _from_copy(url: str, copy: dict[str, Any], trust: Trust) -> Feed:
    """A kept copy as the app may use it, with why the last read failed until one succeeds."""
    feed = parse(url, copy["text"])
    feed.read_at = copy.get("read_at")
    if feed.error:
        return feed
    vetted = _vet(feed, copy["text"].encode("utf-8"), copy.get("sig"), trust)
    if copy.get("unread"):
        vetted.notes.insert(0, copy["unread"])
    return vetted


def kept_feeds(urls: list[str], cache_dir: Any, trust: Any = None) -> list[Feed]:
    """Each listed feed as it was last kept, checked like any read of it; nothing is asked of the network, and a feed
    with no copy yet is left out."""
    kept = _read_cache(cache_dir / CACHE_FILE)
    trusting = trust or (lambda _url: Trust())
    return [_from_copy(url, kept[url], trusting(url)) for url in urls if isinstance(kept.get(url), dict)]


def newer(offered: str, have: str | None) -> bool:
    """Whether the version a catalog offers is a newer one than the version here. Versions that can't be put in order
    are never an update."""
    from packaging.version import InvalidVersion, Version

    try:
        return bool(offered and have) and Version(offered) > Version(str(have))
    except InvalidVersion:
        return False


def read_feeds(
    urls: list[str],
    cache_dir: Any,
    refresh_hours: int,
    *,
    refresh: bool = False,
    web_for: Any = None,
    now: float | None = None,
    trust: Any = None,
    refused_retry_minutes: int = 10,
) -> list[Feed]:
    """Each feed from the kept copy when it is fresh enough, else read again; a feed that can't be read falls back to
    its kept copy, with the reason. A feed is used only when its signature (read from `<address>.sig`) verifies against
    a key `trust(address)` allows, or it is unsigned and marked the person's own; `trust` None trusts nothing. A fresh
    copy that is refused (it doesn't parse, or its signature doesn't verify, as when the list and its signature are
    caught mid-release) falls back to a kept copy that verifies, with a note, and isn't read again for
    `refused_retry_minutes` unless `refresh` asks. A feed that couldn't be reached isn't asked again for
    `UNREACHED_RETRY_SECONDS` unless `refresh` asks."""
    from engine.connectors import ConnectorError
    from engine.net import WebClient

    now = time.time() if now is None else now
    path = cache_dir / CACHE_FILE
    kept = _read_cache(path)
    feeds = []
    changed = False
    trusting = trust or (lambda _url: Trust())

    def vetted(url: str, copy: dict[str, Any]) -> Feed:
        return _from_copy(url, copy, trusting(url))

    def unread(copy: dict[str, Any], kind: str) -> dict[str, Any]:
        return {**copy, "unread": f"couldn't read it just now ({_why_unread(kind)}); showing the copy kept earlier"}

    for url in urls:
        copy = kept.get(url)
        refused_at = float(copy.get("refused_at") or 0) if copy else 0.0
        waiting = bool(refused_at) and now - refused_at < refused_retry_minutes * 60
        fresh = copy and not refresh and (now - float(copy.get("read_at") or 0) < refresh_hours * 3600 or waiting)
        failed_at, failed = _unreached.get((str(path), url), (0.0, ""))
        if not fresh and not refresh and failed and 0 <= now - failed_at < UNREACHED_RETRY_SECONDS:
            feeds.append(vetted(url, unread(copy, failed)) if copy else Feed(url, error=_unread_line(failed)))
            continue
        if not fresh:
            client = web_for(url) if web_for else WebClient([urlsplit(url).hostname or ""])
            try:
                response = client.get(url, headers={"Accept": "application/json, application/yaml, text/plain"})
                if len(response.content) > MAX_FEED_BYTES:
                    raise ConnectorError("outage", "the catalog is too large")
                _unreached.pop((str(path), url), None)
                fresh_copy = {"text": response.content.decode("utf-8", errors="replace"), "read_at": now, "sig": None}
                try:
                    signature = client.get(f"{url}.sig", headers={"Accept": "text/plain"})
                    if len(signature.content) > MAX_SIGNATURE_BYTES:
                        raise ConnectorError("outage", "the signature is too large")
                    fresh_copy["sig"] = signature.text
                except ConnectorError as sig_err:
                    if sig_err.kind != "not_found":
                        raise
                refused = vetted(url, fresh_copy)
                if refused.error:
                    # Not a catalog, signed wrongly or not at all: refused, and never kept in place of an earlier copy.
                    # A kept copy that verifies is shown meanwhile, and the next read waits a few minutes.
                    if copy and not vetted(url, copy).error:
                        copy = {**copy, "unread": REFUSED_NOTE, "refused_at": now}
                        kept[url] = copy
                        changed = True
                        feeds.append(vetted(url, copy))
                    else:
                        feeds.append(refused)
                    continue
                copy = fresh_copy
                kept[url] = copy
                changed = True
            except ConnectorError as err:
                _unreached[(str(path), url)] = (now, err.kind)
                if copy:
                    copy = unread(copy, err.kind)
                    kept[url] = copy
                    changed = True
                    feeds.append(vetted(url, copy))
                else:
                    feeds.append(Feed(url, error=_unread_line(err.kind)))
                continue
            finally:
                if web_for is None:
                    client.close()
        feeds.append(vetted(url, copy))
    if changed:
        write_whole(path, json.dumps({u: kept[u] for u in urls if u in kept}))
    return feeds


def refresh_kept(
    urls: list[str],
    cache_dir: Any,
    refresh_hours: int,
    *,
    trust: Any = None,
    web_for: Any = None,
    refused_retry_minutes: int = 10,
) -> bool:
    """Read every feed again now and keep what came; true when the kept lists or the reason one couldn't be read
    changed, so a screen showing them should read them again."""
    path = cache_dir / CACHE_FILE

    def shown() -> dict[str, Any]:
        return {u: (c.get("text"), c.get("unread")) for u, c in _read_cache(path).items() if isinstance(c, dict)}

    before = shown()
    read_feeds(
        urls,
        cache_dir,
        refresh_hours,
        refresh=True,
        web_for=web_for,
        trust=trust,
        refused_retry_minutes=refused_retry_minutes,
    )
    return shown() != before


# ---- what a pack adds, reaches and keeps -----------------------------------------------------------------------------


def _words(identifier: str) -> str:
    return identifier.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").replace(".", " ")


def _list(value: Any) -> list[str]:
    return [str(v) for v in value if isinstance(v, (str, int))] if isinstance(value, list) else []


def summary(
    provides: dict[str, Any],
    requires: dict[str, Any],
    sign_in_labels: dict[str, str] | None = None,
    supplied: Collection[str] = (),
) -> dict[str, Any]:
    """What a manifest adds, reaches and keeps, in counts and plain names, for the screen to word. A sign-in is named by
    the label its add-on declares for it (`sign_in_labels`, by the sign-in's id); where the add-on isn't running there
    is no label to read, and the entry is empty, so the screen says only that it signs in to a service, never the id.
    `keys` counts the secrets the person gives: the declared ones less those that come with the add-on (`supplied`)."""
    tools = requires.get("tools") if isinstance(requires.get("tools"), list) else []
    levels = [lvl for lvl in _list(requires.get("data_levels")) if lvl in LEVELS] or ["open", "internal"]
    declared = provides.get("connector_reads")
    said = {str(k): str(v) for k, v in declared.items()} if isinstance(declared, dict) else {}
    return {
        "adds": {
            "item_types": [_words(k) for k in _list(provides.get("record_types"))],
            "screens": len(_list(provides.get("panels"))),
            "today": len(_list(provides.get("today"))),
            "ai_work": len(_list(provides.get("ai_task_kinds"))),
            "actions": len(_list(provides.get("actions"))),
            "setup_steps": len(_list(provides.get("setup_steps"))),
            "sources": len(_list(provides.get("connectors"))),
        },
        "reaches": {
            "sign_ins": [(sign_in_labels or {}).get(k, "") for k in _list(provides.get("sign_ins"))],
            "hosts": _list(requires.get("network")),
            "programs": [str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")],
            "keys": len([k for k in _list(requires.get("secrets")) if k not in supplied]),
        },
        "keeps": max(levels, key=LEVELS.index),
        "reads": [
            kind for kind in READS_WORDS if any(kind in reads(c, said) for c in _list(provides.get("connectors")))
        ],
        "core_reads": [r for r in ("coverage", "reading") if r in _list(requires.get("reads"))],
        "acts": len(_list(provides.get("channels"))) or None,
    }


def manifest_summary(
    manifest: Any, sign_in_labels: dict[str, str] | None = None, supplied: Collection[str] = ()
) -> dict[str, Any]:
    """The same summary for an installed plugin, from its checked manifest."""
    data = manifest.model_dump(mode="json")
    return summary(data.get("provides") or {}, data.get("requires") or {}, sign_in_labels, supplied)


def supplied_secrets(sign_ins: Iterable[Any], fits: Callable[[Any], bool]) -> dict[str, set[str]]:
    """By add-on with a running sign-in, the secrets its sign-ins fill with the add-on's own app registration (one that
    allows this app's address, `fits`): the person never gives those. An add-on whose sign-ins have none is listed
    with an empty set."""
    out: dict[str, set[str]] = {}
    for sign_in in sign_ins:
        names = out.setdefault(sign_in.plugin, set())
        if sign_in.default_client_id and fits(sign_in):
            names.add(sign_in.client_id)
            if sign_in.client_secret:
                names.add(sign_in.client_secret)
    return out


def entry_supplied(entry: Entry, running: dict[str, set[str]]) -> Collection[str]:
    """The secrets of a catalog entry that come with it. A running add-on says which (`supplied_secrets`). Before it
    runs, an entry the app's maintainers make that signs in comes with its sign-ins' app registration, which is the only
    way the maintainers' add-ons take keys, so none is asked of the person; any other entry's declared secrets count."""
    if entry.id in running:
        return running[entry.id]
    if entry.maintainers and _list(entry.provides.get("sign_ins")):
        return _list(entry.requires.get("secrets"))
    return ()


# ---- what its AI work costs here -------------------------------------------------------------------------------------


def job_cost(cfg: Config, router: Any, job: AiJob) -> dict[str, Any]:
    """A pack's typical job on this workspace's accounts: its price in USD when the model's prices are known, else
    only its size; `account` False when no account is set up for the work."""
    from engine.ai.router import NoProvider, choices

    role = getattr(cfg.ai.roles, job.role)
    tier = role.tier or "routine"
    size = {"label": job.label, "tokens": job.input_tokens + job.output_tokens, "usd": None, "account": True}
    try:
        choice = choices(cfg, "", job.data_level, tier=tier)[0]
    except (NoProvider, IndexError):
        return {**size, "account": False}
    info = router.model_info(choice)
    if info.input_per_million is None or info.output_per_million is None:
        return size
    usd = (job.input_tokens * info.input_per_million + job.output_tokens * info.output_per_million) / 1e6
    return {**size, "usd": round(usd, 4)}


def compatible(entry: Entry, version: str) -> bool | None:
    """Whether the pack works with this version of the app; None when the feed doesn't say."""
    from packaging.specifiers import InvalidSpecifier, SpecifierSet

    from engine import api_window

    if not entry.plugin_api:
        return None
    try:
        SpecifierSet(entry.plugin_api)
    except InvalidSpecifier:
        return None
    return api_window.served(entry.plugin_api, version) != "outside"
