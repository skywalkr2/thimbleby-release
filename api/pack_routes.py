"""API routes for the Add-ons screen (design 3.11): the packs catalog feeds list, with what each adds, reaches and
keeps and what its AI work costs here, and the plugins this install has."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException

from api.schemas import (
    InstalledPackView,
    Ok,
    PackFeedView,
    PackInstalled,
    PackLibrary,
    PackStarted,
    PackSummary,
    PacksView,
    PackView,
)
from api.scoped import read_scoped, waits_outside
from engine import addon_updates, backup, pack_install, packs
from engine.config import Config, ConfigError, load_config
from engine.legacy_names import addon_entry_points, private_dir
from engine.plugin_api import PLUGIN_API_VERSION
from engine.plugin_manifest import declared_plugins, shipped_plugins, unreadable_plugins
from engine.route_words import refusal_words, said
from engine.shipped import is_shipped_catalog, product
from engine.storage import Store
from engine.worker import Worker
from engine.workspace import Workspace

#: The header an install refusal carries when a read token for the release's host would fix it, so the screen can ask
#: for one in place.
NEEDS = "X-Cockpit-Needs"


def _sentence(text: str) -> str:
    """A refusal as a sentence: capitalized, with its full stop."""
    text = text.strip()
    return (text[:1].upper() + text[1:]).rstrip(".") + "."


def _saved(ws: Workspace, cfg: Config) -> Config:
    """The settings as the files hold them now: an add-on turned off since the start is off here, though it runs until
    the restart."""
    try:
        return load_config(ws.config_dir, env=dict(os.environ))
    except ConfigError:
        return cfg


def entry_in(ws: Workspace, cfg: Config, pack_id: str, *, refresh: bool = False) -> packs.Entry:
    """The catalog entry for an add-on, from the catalogs as the settings list them now; `refresh` reads them again
    instead of using what was kept."""
    settings = _saved(ws, cfg).workspace.plugins.catalog
    feeds = packs.read_feeds(
        packs.feed_urls(_saved(ws, cfg), product()),
        ws.private_dir,
        settings.refresh_hours,
        refresh=refresh,
        trust=packs.trust_for(_saved(ws, cfg), product()),
        refused_retry_minutes=settings.refused_retry_minutes,
    )
    for feed in feeds:
        for entry in feed.entries:
            if entry.id == pack_id:
                return entry
    raise HTTPException(status_code=404, detail=said("routes.no_catalog_lists_an_addon_called_packid", pack_id=pack_id))


def build_pack_router(ws: Workspace, cfg: Config, store: Store, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))
    host = store.plugins

    def apply_in_place() -> bool:
        """The person's own add-on change is applied by the app replacing itself in place, between requests, when this
        copy can; otherwise it waits for the restart the person chooses."""
        if not worker.can_restart:
            return False
        worker.request_restart()
        return True

    def costs(entry: packs.Entry) -> list[dict]:
        from engine.ai.router import Router

        router = Router(cfg, store, env=os.environ)
        found = []
        for job in entry.ai_jobs:
            try:
                found.append(packs.job_cost(cfg, router, job))
            except Exception:  # noqa: BLE001 - a price that can't be looked up shows the job's size alone
                found.append(
                    {"label": job.label, "tokens": job.input_tokens + job.output_tokens, "usd": None, "account": True}
                )
        return found

    def libraries_of(entry: packs.Entry) -> tuple[list[tuple[str, str]], str | None]:
        """What an install of this entry would add besides the pack: its libraries that fit this computer and aren't in
        place already; or why none can be chosen (a library with no build for this computer)."""
        if entry.release is None or not entry.release.libraries:
            return [], None
        try:
            return pack_install.to_add(pack_install.select(entry.release.libraries)), None
        except pack_install.InstallError as err:
            return [], _sentence(str(err))

    def signed_in() -> dict[str, bool]:
        """For each running add-on that signs in, whether any of its sign-ins is signed in."""
        from engine.sign_in import status

        found: dict[str, bool] = {}
        for sign_in in host.sign_ins().values():
            ok = status(private_dir(ws.root) / "keys" / sign_in.plugin, sign_in) == "signed_in"
            found[sign_in.plugin] = found.get(sign_in.plugin, False) or ok
        return found

    def view(refresh: bool) -> PacksView:

        # Which add-ons the app installed from this screen (and so can take away again), by the name they run under.
        mine = {
            ep.name for ep in addon_entry_points() if ep.dist is not None and pack_install.installed_here(ep.dist.name)
        }
        now = _saved(ws, cfg)  # a catalog added since the start is listed at once
        settings = now.workspace.plugins.catalog
        product_facts = product()
        feeds = packs.read_feeds(
            packs.feed_urls(now, product_facts),
            ws.private_dir,
            settings.refresh_hours,
            refresh=refresh,
            trust=packs.trust_for(now, product_facts),
            refused_retry_minutes=settings.refused_retry_minutes,
        )
        # As saved now: an add-on just turned on shows as on (it starts after the restart the person chooses).
        try:
            enabled = set(load_config(ws.config_dir, env=dict(os.environ)).workspace.plugins.enabled)
        except ConfigError:
            enabled = set(cfg.workspace.plugins.enabled)
        on_disk = {m.name: m for m in declared_plugins(ws.config_dir, None)}
        shipped = shipped_plugins()
        # Removed while another add-on of the same file stayed: not installed, unless turned on again by hand.
        gone = pack_install.removed_entries(ws.private_dir) - enabled
        signed = signed_in()
        # What each running add-on calls its sign-ins, by id; a pack that isn't running has no label to read.
        labels = {name: sign_in.label for name, sign_in in host.sign_ins().items()}
        # The secrets each running add-on's sign-ins fill with its own app registration: not keys the person gives.
        supplied = packs.supplied_secrets(host.sign_ins().values(), host.default_app_fits)
        files = {e.id: e.release.sha256 for feed in feeds for e in feed.entries if e.release is not None}
        available = []
        for feed in feeds:
            for entry in feed.entries:
                adds, problem = libraries_of(entry)
                manifest = None if entry.id in gone else host.manifests.get(entry.id) or on_disk.get(entry.id)
                here = on_disk.get(entry.id) if manifest is not None else None
                available.append(
                    PackView(
                        id=entry.id,
                        name=entry.name,
                        summary=entry.summary,
                        publisher=entry.publisher,
                        maintainers=entry.maintainers,
                        updated=entry.updated,
                        version=entry.version,
                        price=entry.price.model_dump(),
                        homepage=entry.homepage,
                        homepage_domain=urlsplit(entry.homepage).hostname if entry.homepage else None,
                        install=entry.install,
                        compatible=packs.compatible(entry, PLUGIN_API_VERSION),
                        installed_version=manifest.version if manifest else None,
                        update_ready=here is not None
                        and packs.newer(entry.version, here.version)
                        and packs.compatible(entry, PLUGIN_API_VERSION) is not False,
                        waiting_version=here.version
                        if here is not None and manifest is not None and here.version != manifest.version
                        else None,
                        enabled=entry.id in enabled,
                        what=PackSummary(
                            **packs.summary(
                                entry.provides, entry.requires, labels, packs.entry_supplied(entry, supplied)
                            )
                        ),
                        installable=entry.release is not None and cfg.server.mode == "local" and problem is None,
                        libraries=[PackLibrary(name=n, version=v) for n, v in adds],
                        library_problem=problem,
                        removable=entry.id in mine and entry.id not in gone,
                        costs=costs(entry),
                        feed=urlsplit(feed.url).hostname or "",
                        unsigned=feed.unsigned_own,
                        release_host=(urlsplit(entry.release.url).hostname or None) if entry.release else None,
                        file=entry.release.sha256 if entry.release else None,
                        signed_in=signed.get(entry.id) if entry.id in enabled else None,
                    )
                )
        installed = [
            InstalledPackView(
                name=name,
                version=manifest.version,
                description=manifest.description,
                enabled=name in enabled,
                state=host.status[name].state if name in host.status else "off",
                reason=host.status[name].reason if name in host.status else None,
                what=PackSummary(**packs.manifest_summary(manifest, labels, supplied.get(name, ()))),
                removable=name in mine,
                file=files.get(name),
                signed_in=signed.get(name) if name in enabled else None,
            )
            for name, manifest in sorted({**on_disk, **host.manifests}.items())
            # The app's own samples and kits show only when turned on, or in a sandbox workspace for trying them.
            if (name in enabled or name not in shipped or cfg.workspace.demo) and name not in gone
        ]
        # One whose plugin.yaml can't be read is listed too, with why, so it can be turned off or removed from here.
        listed = {item.name for item in installed}
        for name, why in sorted(unreadable_plugins(ws.config_dir).items()):
            if name in listed or name in gone:
                continue
            status = host.status.get(name)
            installed.append(
                InstalledPackView(
                    name=name,
                    version=None,
                    description="",
                    enabled=name in enabled,
                    state=status.state if status is not None else "off",
                    reason=(status.reason if status is not None else None) or why,
                    what=PackSummary(**packs.summary({}, {}, labels)),
                    removable=name in mine,
                    file=files.get(name),
                )
            )
        installed.sort(key=lambda item: item.name)
        return PacksView(
            enabled=settings.enabled,
            feeds=[
                PackFeedView(
                    domain=urlsplit(f.url).hostname or "",
                    error=f.error,
                    notes=f.notes,
                    read_at=datetime.fromtimestamp(f.read_at, UTC).isoformat() if f.read_at else None,
                    address=f.url,
                    removable=f.url in settings.feeds,
                    own=settings.shipped_feed and is_shipped_catalog(f.url, product_facts),
                    signed=f.signed,
                    unsigned=f.unsigned_own,
                )
                for f in feeds
            ],
            available=available,
            installed=installed,
        )

    @r.post("/packs/{pack_id}/install")
    @waits_outside
    def install(pack_id: str, then_on: bool = False) -> PackInstalled:
        """Install (or update) an add-on from the release file its catalog entry names, checked against the entry's
        checksum. It isn't turned on; the app takes it in at once, in place, where this copy can swap itself, else
        after the restart the person chooses. With `then_on` the screen turns it on next: that turn-on is what the app
        takes in, once, so the install asks for nothing by itself and the swap never cuts off the turn-on."""
        from engine.secrets import SecretError, resolve_secret

        if cfg.server.mode != "local":
            raise HTTPException(status_code=400, detail=said("routes.a_hosted_apps_addons_are_installed_with"))
        entry = entry_in(ws, cfg, pack_id)
        if entry.release is None:
            raise HTTPException(
                status_code=409,
                detail=said("routes.name_has_no_release_the_app_can", name=entry.name, install=entry.install),
            )

        def fetch(current: packs.Entry) -> tuple[bytes, list[bytes]]:
            """The release and the libraries that fit this computer, downloaded and checked."""
            assert current.release is not None
            host_name = urlsplit(current.release.url).hostname or ""
            ref = _saved(ws, cfg).workspace.plugins.catalog.release_tokens.get(host_name)
            token = resolve_secret(ref) if ref else None
            chosen = pack_install.select(current.release.libraries)
            data = pack_install.download(current.release.url, current.release.sha256, token)
            # A read token goes only to the release's own host, never to another host a library is kept on.
            blobs = [
                pack_install.download(
                    lib.url, lib.sha256, token if (urlsplit(lib.url).hostname or "") == host_name else None
                )
                for lib in chosen
            ]
            return data, blobs

        try:
            try:
                data, blobs = fetch(entry)
            except pack_install.NeedsToken:
                # The catalog is kept for a while: when the release can't be reached or read, the catalog is read once
                # more, and a release that changed since is tried once. Never more than that.
                try:
                    fresh = entry_in(ws, cfg, pack_id, refresh=True)
                except HTTPException:
                    fresh = None
                if fresh is None or fresh.release is None or fresh.release == entry.release:
                    raise
                data, blobs = fetch(fresh)
            # An install or an update changes what the app runs, so a backup comes first; without one nothing changes.
            backup.backup_before(ws, backup.live(ws, cfg))
            done = pack_install.install(data, None, blobs)
        except backup.BackupFirstFailed as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        except SecretError:
            raise HTTPException(
                status_code=409,
                detail=said("routes.the_access_key_saved_for_this_addon"),
                headers={NEEDS: "read-token"},
            ) from None
        except pack_install.NeedsToken as err:
            raise HTTPException(status_code=409, detail=_sentence(str(err)), headers={NEEDS: "read-token"}) from None
        except pack_install.InstallError as err:
            raise HTTPException(status_code=409, detail=_sentence(str(err))) from None
        except OSError:
            # Reading the add-ons folder failed before anything in it was changed (writing is taken back inside).
            raise HTTPException(
                status_code=409, detail=said("routes.the_addon_couldnt_be_written_nothing_changed")
            ) from None
        # The file is in place again for every add-on it holds, so none of them reads as removed any more.
        together = pack_install.entries_in(done.name)
        pack_install.set_removed(ws.private_dir, [pack_id, *together], False)
        if any(host.active(name) for name in {pack_id, *together}):
            # A running add-on was updated: work waits for the swap rather than mix old and new files.
            worker.add_ons_changed()
        # The app takes in what the person just installed by replacing itself in place, where this copy can; when the
        # screen turns it on next, that turn-on does it instead.
        applying = False if then_on else apply_in_place()
        return PackInstalled(
            name=done.name,
            version=done.version,
            needs_restart=not applying,
            applying=applying or None,
            libraries=[PackLibrary(name=n, version=v) for n, _, v in (item.partition(" ") for item in done.libraries)],
        )

    def offered(pack_id: str) -> addon_updates.Update:
        """The update on offer for an add-on; one that isn't any more is refused."""
        found = next((u for u in addon_updates.offered(ws, cfg) if pack_id in u.ids), None)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.that_version_isnt_on_offer_any_more"))
        return found

    @r.post("/packs/{pack_id}/update/later")
    def put_off(pack_id: str) -> Ok:
        """Leave the newer version of an add-on for now: Today offers it again when a newer one comes. Undo is POST
        /packs/{pack_id}/update/later/undo."""
        addon_updates.later(ws.private_dir, offered(pack_id))
        worker.events.changed()
        return Ok(ok=pack_id)

    @r.post("/packs/{pack_id}/update/later/undo")
    def put_off_undo(pack_id: str) -> Ok:
        """Take Not now back: the update is on Today again."""
        addon_updates.later(ws.private_dir, offered(pack_id), on=False)
        worker.events.changed()
        return Ok(ok=pack_id)

    @r.post("/packs/{pack_id}/start-again")
    def start_again(pack_id: str) -> PackStarted:
        """Start again an add-on the app turned off while it runs (it kept failing), or the parts of a running one it
        turned off. One turned off as the app started is retried by the app replacing itself in place, where this copy
        can; otherwise after the restart the person chooses."""
        if pack_id not in set(_saved(ws, cfg).workspace.plugins.enabled):
            raise HTTPException(status_code=409, detail=said("routes.packid_isnt_turned_on", pack_id=pack_id))
        if host.start_again(pack_id):
            return PackStarted(name=pack_id, running=True, needs_restart=False)
        applying = apply_in_place()
        status = host.status.get(pack_id)
        return PackStarted(
            name=pack_id,
            running=False,
            needs_restart=not applying,
            applying=applying or None,
            reason=status.reason if status is not None else None,
        )

    @r.post("/packs/{pack_id}/uninstall")
    def uninstall(pack_id: str) -> PackInstalled:
        """Remove an add-on installed from this screen. Its records and settings stay; turn it off first. When other
        installed add-ons come in the same file, only this one is taken away (it is left off and reads as not
        installed) and the file stays for the others; the file goes with the last of them."""

        if pack_id in set(_saved(ws, cfg).workspace.plugins.enabled):
            raise HTTPException(status_code=409, detail=said("routes.turn_it_off_first_then_remove_it"))
        found = next((ep for ep in addon_entry_points() if ep.name == pack_id), None)
        if found is None or found.dist is None:
            raise HTTPException(
                status_code=404, detail=said("routes.packid_isnt_installed_as_a_package", pack_id=pack_id)
            )
        # Read before the files go: the package's metadata is among them.
        name, version = found.dist.name, found.dist.version
        if not pack_install.installed_here(name):
            raise HTTPException(
                status_code=409, detail=_sentence(f"{name} was installed another way, so it is removed the same way")
            )
        together = pack_install.entries_in(name)
        gone = pack_install.removed_entries(ws.private_dir)
        # Counted before anything is deleted: the other installed add-ons that use this file.
        using = [n for n in together if n != pack_id and n not in gone]
        # Taking an add-on away changes what the app runs, so a backup comes first; without one nothing changes.
        try:
            backup.backup_before(ws, backup.live(ws, cfg))
        except backup.BackupFirstFailed as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if using:
            pack_install.set_removed(ws.private_dir, [pack_id], True)
            return PackInstalled(name=name, version=version, needs_restart=False, file_kept=True, still_used_by=using)
        # Turned off but still running until the restart: its files go now, so work waits for that restart.
        running = any(host.active(n) for n in {pack_id, *together})
        try:
            pack_install.remove(name)
        except pack_install.InstallError as err:
            raise HTTPException(status_code=409, detail=_sentence(str(err))) from None
        pack_install.set_removed(ws.private_dir, together, False)
        applying = False
        if running:
            worker.add_ons_changed()
            applying = apply_in_place()
        return PackInstalled(name=name, version=version, needs_restart=not applying, applying=applying or None)

    @r.get("/packs")
    @waits_outside
    def listed() -> PacksView:
        return view(refresh=False)

    @r.post("/packs/refresh")
    @waits_outside
    def refreshed() -> PacksView:
        return view(refresh=True)

    return r
