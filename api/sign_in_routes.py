"""API routes for signing in to a service an add-on connects to: the sign-ins add-ons declare and whether each is
signed in, starting one (the screen opens the service's page), the address the service sends the person back to, and
signing out."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import time
from html import escape
from typing import Literal
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from api.schemas import (
    Ok,
    SignInAccount,
    SignInApp,
    SignInOutcome,
    SignInStarted,
    SignInStep,
    SignInStopActing,
    SignInView,
)
from api.scoped import read_scoped, waits_outside
from engine import act_accounts, audit
from engine import sign_in as flow
from engine.config import Config, ConfigError, load_config
from engine.connectors import ConnectorError
from engine.legacy_names import private_dir
from engine.route_words import refusal_words, said
from engine.settings import SettingsError
from engine.sides import word
from engine.sign_in_sources import not_read, refused_accounts, sign_in_of, start_sources
from engine.storage import Store
from engine.worker import Worker
from engine.workspace import Workspace

#: How the page that ends a sign-in in the person's own browser looks: the app's paper, ink and card, in light and dark,
#: in type every computer has, since that page loads nothing.
AWAY_STYLE = (
    ":root{color-scheme:light dark;--canvas:#f6f0e6;--card:#fffcf7;--line:#e8dfd0;--ink:#171717;--soft:#57534e}"
    "@media(prefers-color-scheme:dark){:root{--canvas:#120f0e;--card:#1a1716;--line:#322c29;--ink:#f4f4f2;--soft:#aaaead}}"
    "body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--canvas);color:var(--ink);"
    "font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif}"
    "main{box-sizing:border-box;width:min(440px,calc(100% - 32px));padding:32px;background:var(--card);"
    "border:1px solid var(--line);border-radius:12px}"
    "h1{margin:0 0 8px;font:600 28px/1.2 Georgia,'Times New Roman',serif}p{margin:0;color:var(--soft)}"
    ".app{margin:0 0 20px;font:600 18px/1.3 Georgia,'Times New Roman',serif;color:var(--ink)}"
)

log = logging.getLogger(__name__)


# Sign-ins started from a window that opens the service's page in the person's own browser: the browser comes back to a
# page that only says how it went, and the window asks for the outcome by its ticket. Kept for the process, as the
# pending sign-ins are, so a rebuilt app still knows them.
away: dict[str, str] = {}
outcomes: dict[str, tuple[float, SignInOutcome]] = {}


def build_sign_in_router(ws: Workspace, cfg: Config, store: Store, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))
    host = store.plugins
    prefix = "" if cfg.server.base_path == "/" else cfg.server.base_path

    def keys(plugin: str):
        return private_dir(ws.root) / "keys" / plugin

    def find(name: str) -> flow.SignIn:
        found = host.sign_ins().get(name)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_signin_name", name=name))
        return found

    local = cfg.server.mode == "local"

    def lost_with_registration(s: flow.SignIn, had: bool) -> None:
        """Changing the app registration forgets the sign-in made with the one it replaces; that is a sign-out."""
        if had:
            audit.record(store, "sign_out", s.name, label=s.label, detail="The app registration it used was changed.")

    def acting_of(s: flow.SignIn, a: flow.Account, now_cfg: Config) -> dict:
        """What an account says about acting: the switch, its id and any acting scope not granted when it is on.
        The switch is read from the settings as they are now (`now_cfg`), not from the config the router was built
        with, which a Settings save does not update."""
        if not a.address or not s.acting_scopes:
            return {}
        account = act_accounts.account_id(s.name, a.address)
        on = act_accounts.acting_on(now_cfg, account)
        return {
            "acting": on,
            "acting_id": account,
            "acting_missing": flow.missing_acting(s, flow.allowed_scopes(s, a.tokens)) if on else [],
        }

    def view(s: flow.SignIn) -> SignInView:
        refused_ids = refused_accounts(store, cfg)
        now_cfg = load_config(ws.config_dir, env=dict(os.environ)) if s.acting_scopes else cfg
        client_id, _, source = host.sign_in_app(s, ws.root)
        status = flow.status(keys(s.plugin), s)
        accounts = flow.list_accounts(keys(s.plugin), s)
        # An account whose sources the service refused at their last read needs signing in again, though its own
        # tokens look valid here.
        refused = {
            flow.account_key(src.account)
            for src in cfg.watch.sources
            if src.account
            and src.id in refused_ids
            and src.connector.split("/", 1)[0] == s.plugin
            and getattr(sign_in_of(ws, store, src), "name", s.name) == s.name
        }
        return SignInView(
            can_act=bool(s.acting_scopes),
            name=s.name,
            label=s.label,
            status=status,
            ready=bool(client_id),
            callback=flow.redirect_uri(cfg.server),
            allows=list(s.allows),
            account=accounts[0].address if accounts else None,
            accounts=[
                SignInAccount(
                    key=a.key,
                    address=a.address,
                    status="expired"  # type: ignore[arg-type]
                    if flow.account_status(a) == "expired" or (a.address and flow.account_key(a.address) in refused)
                    else "signed_in",
                    missing=flow.missing(s, flow.allowed_scopes(s, a.tokens)),
                    **acting_of(s, a, now_cfg),
                )
                for a in accounts
            ],
            several=s.account is not None,
            missing=flow.missing(s, flow.granted(keys(s.plugin), s)) if status == "signed_in" else [],
            app=source,  # type: ignore[arg-type]
            app_note=s.default_app_note if source == "add-on" else None,
            can_paste=local and source != "workspace",
            needs_secret=bool(s.client_secret),
            set_aside=(keys(s.plugin) / f"{s.client_id}.set-aside").is_file(),
            default_unusable=bool(s.default_client_id) and not host.default_app_fits(s),
            own_app_steps=[SignInStep(text=text, link=link) for text, link in s.own_app_steps],
            not_reading=not_read(ws, s, host.connectors()) if status == "signed_in" else [],
        )

    @r.get("/sign-ins")
    def sign_ins() -> list[SignInView]:
        return [view(s) for s in host.sign_ins().values()]

    @r.post("/sign-ins/{name:path}/sources")
    def start_reading(name: str) -> SignInView:
        """Start reading what the add-on reads by default for this sign-in (the inbox, the calendar), where nothing
        reads with that connector yet: one click instead of filling in a source by hand."""
        s = find(name)
        if flow.status(keys(s.plugin), s) != "signed_in":
            raise HTTPException(status_code=409, detail=said("routes.sign_in_to_label_first", label=s.label))
        from engine.settings import SettingsConflict, SettingsError

        try:
            if start_sources(ws, cfg, store, s, again=True):
                worker.read_sources_now()
        except (SettingsConflict, SettingsError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        return view(s)

    @r.post("/sign-ins/{name:path}/app")
    def paste_app(name: str, body: SignInApp) -> SignInView:
        """Use the person's own app registration for this sign-in, kept on this computer. Signing in starts over."""
        s = find(name)
        if not local:
            raise HTTPException(
                status_code=400,
                detail=said("routes.on_a_hosted_app_the_registration_is"),
            )
        if host.sign_in_app(s, ws.root)[2] == "workspace":
            raise HTTPException(
                status_code=409, detail=said("routes.the_workspaces_settings_already_set_this_registration")
            )
        if s.client_secret and not (body.client_secret or "").strip():
            raise HTTPException(status_code=400, detail=said("routes.this_service_also_gives_a_client_secret"))
        had = flow.kept(keys(s.plugin), s) is not None
        flow.paste_app(keys(s.plugin), s, body.client_id, body.client_secret if s.client_secret else None)
        lost_with_registration(s, had)
        return view(s)

    @r.post("/sign-ins/{name:path}/app/set-aside")
    def set_aside_app(name: str) -> SignInView:
        """Stop using the pasted registration (the add-on's own is used, if it has one); it can be brought back."""
        s = find(name)
        had = flow.kept(keys(s.plugin), s) is not None
        if not flow.set_aside_app(keys(s.plugin), s):
            raise HTTPException(status_code=404, detail=said("routes.no_registration_was_pasted_for_this_signin"))
        lost_with_registration(s, had)
        return view(s)

    @r.post("/sign-ins/{name:path}/app/bring-back")
    def bring_back_app(name: str) -> SignInView:
        s = find(name)
        had = flow.kept(keys(s.plugin), s) is not None
        if not flow.bring_back_app(keys(s.plugin), s):
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_registration_to_bring_back"))
        lost_with_registration(s, had)
        return view(s)

    def forget_old(now: float) -> None:
        for ticket in [k for k, (at, _) in outcomes.items() if now - at > 2 * flow.PENDING_SECONDS]:
            del outcomes[ticket]

    @r.post("/sign-ins/{name:path}/start")
    def start(
        name: str,
        acting: bool = False,
        account: str | None = None,
        away_from_app: bool = False,
        turn_on: bool = False,
    ) -> SignInStarted:
        """The address of the service's sign-in page. With `acting` it asks for the acting access as well as reading
        (the person turned acting on for the account); without it, reading only. With `account` (an address), the
        sign-in is for that account: if the service answers with another address, nothing is kept. With
        `away_from_app`, the page opens in the person's own browser: the answer carries a ticket to ask for the outcome
        with, and the browser is told only how it went. With `turn_on` beside `acting`, acting is switched on for the
        account that comes back, once it is known and the access was given; one already signed in keeps its choice."""
        s = find(name)
        if acting and not s.acting_scopes:
            raise HTTPException(status_code=409, detail=said("routes.label_has_no_acting_access_to_ask", label=s.label))
        if not acting and account and s.acting_scopes:
            # Signing an account in again asks the acting access whenever acting is on for it, whatever its kept tokens
            # say: a sign-in withdrawn, narrowed or left unfinished is how the person gets it back.
            acting = act_accounts.acting_on(
                load_config(ws.config_dir, env=dict(os.environ)), act_accounts.account_id(s.name, account)
            )
        try:
            url = flow.start(
                s,
                host.sign_in_app(s, ws.root)[0] or "",
                flow.redirect_uri(cfg.server),
                acting=acting,
                expected=account,
                turn_on=turn_on,
            )
        except flow.SignInError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if not away_from_app:
            return SignInStarted(url=url)
        state = (parse_qs(urlsplit(url).query).get("state") or [""])[0]
        ticket = secrets.token_urlsafe(24)
        now = time.monotonic()
        forget_old(now)
        if state:
            away[state] = ticket
        outcomes[ticket] = (now, SignInOutcome(outcome="waiting", name=s.name))
        return SignInStarted(url=url, ticket=ticket)

    @r.post("/sign-ins/{name:path}/stop-acting")
    @waits_outside
    def stop_acting(name: str, account: str, away_from_app: bool = False) -> SignInStopActing:
        """Acting was turned off for an account (`account` is its id as `watch.acting` names it): ask the service to
        drop the wider access (RFC 7009, when it offers a way), forget the account's tokens so its sources wait with the
        usual line to sign in again, and start a sign-in that asks for the reading access only. An account that never
        had the wider access is left as it is."""
        s = find(name)
        if act_accounts.kind_of(account) != s.name or not s.acting_scopes:
            raise HTTPException(
                status_code=409, detail=said("routes.label_has_no_acting_access_to_drop", label=s.label)
            )
        # Read at call time: the settings save writes the files, and the config this router was built with is older.
        if act_accounts.acting_on(load_config(ws.config_dir, env=dict(os.environ)), account):
            raise HTTPException(status_code=409, detail=said("routes.acting_is_still_on_for_that_account"))
        address = act_accounts.name_of(account)
        held = next(
            (a for a in flow.list_accounts(keys(s.plugin), s) if (a.address or "").lower() == address.lower()), None
        )
        if held is None:
            raise HTTPException(status_code=404, detail=said("routes.that_account_isnt_signed_in"))
        if len(flow.missing_acting(s, flow.allowed_scopes(s, held.tokens))) == len(s.acting_scopes):
            return SignInStopActing(revoke="reading_only")
        revoked: Literal["withdrawn", "failed", "unsupported"] = "unsupported"
        if s.revoke_url:
            from engine.net import WebClient

            web = WebClient(list(host.manifests[s.plugin].requires.network))
            try:
                ok = flow.revoke(web, s, held.tokens, host.sign_in_app(s, ws.root)[0])
            finally:
                web.close()
            revoked = "withdrawn" if ok else "failed"
        flow.forget(keys(s.plugin), s, held.key)
        audit.record(
            store,
            "sign_out",
            s.name,
            label=s.label,
            detail=" ".join(
                x
                for x in (
                    held.address,
                    "Acting was turned off; the service was told to withdraw the wider access."
                    if revoked == "withdrawn"
                    else "Acting was turned off.",
                )
                if x
            ),
        )
        worker.read_account_soon(s, held.address)  # its sources fail at once, so Today says to sign in again
        started = start(name, acting=False, account=held.address, away_from_app=away_from_app)
        return SignInStopActing(revoke=revoked, url=started.url, ticket=started.ticket)

    @r.get("/sign-ins/outcome/{ticket}")
    def outcome(ticket: str) -> SignInOutcome:
        """How a sign-in opened in the person's own browser went: `waiting` until the service sends the browser back,
        and `expired` once the sign-in is too old for its answer to be taken."""
        held = outcomes.get(ticket)
        if held is None:
            return SignInOutcome(outcome="expired")
        at, result = held
        if result.outcome == "waiting" and time.monotonic() - at > flow.PENDING_SECONDS:
            return SignInOutcome(outcome="expired", name=result.name)
        return result

    def told(query: str, ticket: str) -> HTMLResponse:
        """Keep the outcome for the window that asked, and tell the person's browser, in plain words, how it went."""
        got = {k: v[0] for k, v in parse_qs(query).items()}
        result = SignInOutcome(
            outcome=got.get("sign_in", "failed"),
            name=got.get("name"),
            error=got.get("error", ""),
            detail=got.get("detail", ""),
            address=got.get("address"),
            expected=got.get("expected"),
            again=got.get("again"),
            acting=got.get("acting"),
            lacks=got.get("lacks", "").split(),
        )
        outcomes[ticket] = (time.monotonic(), result)
        key = "sign_in.away.done" if result.outcome == "done" else "sign_in.away.not_done"
        heading, rest = escape(word(cfg, key), quote=False), escape(word(cfg, "sign_in.away.back"), quote=False)
        app_name = escape(word(cfg, "sign_in.away.app"), quote=False)
        page = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{heading}</title><style>{AWAY_STYLE}</style></head>"
            f'<body><main><p class="app">{app_name}</p><h1>{heading}</h1><p>{rest}</p></main></body></html>'
        )
        # The one style on the page is allowed by its hash; nothing else can load or run there.
        digest = base64.b64encode(hashlib.sha256(AWAY_STYLE.encode()).digest()).decode()
        headers = {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": f"default-src 'none'; style-src 'sha256-{digest}'; frame-ancestors 'none'",
        }
        return HTMLResponse(page, headers=headers)

    def go_back(query: str) -> HTMLResponse:
        """A page that takes the person back into the app. The page it gives is the app's own address, where the
        browser's stored session is found again."""
        target = escape(f"{prefix}/?{query}", quote=True)
        page = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta http-equiv="refresh" content="0;url={target}"><title>Back to the app</title></head>'
            f'<body><p><a href="{target}">Back to the app</a></p></body></html>'
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    def switch_acting(s: flow.SignIn, address: str, on: bool) -> bool:
        """Switch acting on for an account that has just been signed in, as its box in Settings does, or off for one
        that was signed out. Returns whether it stands as asked."""
        from engine import settings as config_screens

        account = act_accounts.account_id(s.name, address)
        for _ in range(3):  # a save made at the same moment moves the settings on: look again, then save
            read = config_screens.fingerprint(ws.config_dir)
            now_cfg = load_config(ws.config_dir, env=dict(os.environ))
            if act_accounts.acting_on(now_cfg, account) == on:
                return True
            others = [a for a in now_cfg.watch.acting if not act_accounts.same(account, a)]
            try:
                config_screens.save(
                    ws,
                    cfg,
                    store,
                    changes={"watch.acting": [*others, account] if on else others},
                    reset=[],
                    read_fingerprint=read,
                    env=dict(os.environ),
                )
            except config_screens.SettingsConflict:
                continue
            worker.apply_live()
            return True
        return False

    @r.get("/sign-ins/callback", include_in_schema=False)
    @waits_outside
    def callback(state: str = "", code: str = "", error: str = "", error_description: str = "") -> HTMLResponse:
        """The service sends the person back here; the screen then says how it went, with the service's own code
        and words when it refused (shown as text). Served with no session (see OPEN_PATHS): only a
        state this app issued, unexpired and unused, does anything."""
        ticket = away.pop(state, None)

        def back(query: str) -> HTMLResponse:
            """A sign-in started from the app's window is answered there; any other goes back into the app."""
            return told(query, ticket) if ticket else go_back(query)

        s = flow.pending_sign_in(state)
        if error:
            if s is not None:
                flow.drop_pending(state)
            words = urlencode(
                {"sign_in": "refused", "error": error[:80], "detail": " ".join(error_description.split())[:300]}
            )
            return back(words)
        if s is None or not code:
            return back("sign_in=expired")
        from engine.net import WebClient

        web = WebClient(list(host.manifests[s.plugin].requires.network))
        expected = flow.pending_expected(state)
        turn_on = flow.pending_turn_on(state)
        try:
            client_id, client_secret, _ = host.sign_in_app(s, ws.root)
            done, tokens = flow.finish(state, code, web, client_id or "", client_secret)
            # Whose account this is is read with the new tokens before they are kept, so each account is kept under
            # its own address; signing in again to an account replaces its tokens.
            address = host.read_account(done, ws.root, tokens)
            # An add-on that names its accounts but whose name couldn't be read can't say whose tokens these are: they
            # are not kept, so they never stand in for (or replace) another account.
            if done.account is not None and not address:
                return back(f"sign_in=failed&name={quote(done.name)}&error=unnamed")
            # Signing in again to one account, as another: nothing is kept and the other account isn't added. The
            # person is told which address came back and which one to sign in as.
            if expected and address and not flow.same_account(address, expected):
                return back(
                    f"sign_in=different&name={quote(done.name)}&address={quote(address[:200])}&expected={quote(expected[:200])}"
                )
            # Signing in again to an account that is already signed in replaces its tokens: the screen says it was
            # refreshed, not added.
            refreshed = bool(address) and any(
                a.address and flow.same_account(a.address, address) for a in flow.list_accounts(keys(done.plugin), done)
            )
            flow.keep(keys(done.plugin), done, flow.carry_renewal(keys(done.plugin), done, tokens, address), address)
        except (flow.SignInError, ConnectorError):
            return back(f"sign_in=failed&name={quote(s.name)}")
        finally:
            web.close()
        host.signed_in(done, ws.root, address)
        audit.record(store, "sign_in", done.name, label=done.label, detail=address)
        try:
            if start_sources(ws, cfg, store, done, accounts=[address]):
                worker.read_sources_now()
        except Exception as err:  # the sign-in stands; the person can still add the sources by hand
            log.warning("Couldn't start the sources for %s: %s", done.name, err)
        # Every source of this account is read at once, signing in again included.
        worker.read_account_soon(done, address)
        again = f"&again={quote(address[:200])}" if refreshed and address else ""
        allowed = flow.allowed_scopes(done, tokens)
        lacks = flow.missing(done, allowed)
        choice = ""
        if turn_on and refreshed:
            choice = "&acting=as_before"
        elif turn_on:
            not_given = flow.missing_acting(done, allowed)
            lacks = [*lacks, *not_given]
            on = False
            if address and not not_given:
                try:
                    on = switch_acting(done, address, True)
                except (SettingsError, ConfigError, OSError) as err:  # the sign-in stands; Settings has the same switch
                    log.warning("Couldn't switch acting on for %s: %s", done.name, err)
            choice = "&acting=on" if on else "&acting=off"
        named = f"&lacks={quote(' '.join(lacks))}" if lacks else ""
        return back(f"sign_in=done&name={quote(s.name)}{again}{choice}{named}")

    @r.delete("/sign-ins/{name:path}")
    @waits_outside
    def sign_out(name: str, account: str | None = None) -> Ok:
        """Sign out of a service: one account, by its key (`?account=`), or every account when none is named. Only the
        sources reading with a signed-out account stop, with the usual line asking to sign in again."""
        s = find(name)
        accounts = [a for a in flow.list_accounts(keys(s.plugin), s) if account is None or a.key == account]
        if account is not None and not accounts:
            raise HTTPException(status_code=404, detail=said("routes.that_account_isnt_signed_in"))
        withdrawn_all = {}
        if s.revoke_url:
            from engine.net import WebClient

            web = WebClient(list(host.manifests[s.plugin].requires.network))
            try:
                client_id = host.sign_in_app(s, ws.root)[0]
                for a in accounts:
                    withdrawn_all[a.key] = flow.revoke(web, s, a.tokens, client_id)
            finally:
                web.close()
        for a in accounts:
            if a.address:
                # Signing in to it later starts as setup says it does: it only reads until the person says otherwise.
                try:
                    switch_acting(s, a.address, False)
                except (SettingsError, ConfigError, OSError) as err:
                    log.warning("Couldn't switch acting off for %s: %s", s.name, err)
            if flow.forget(keys(s.plugin), s, a.key):
                detail = "The service was told to withdraw the access." if withdrawn_all.get(a.key) else None
                audit.record(
                    store,
                    "sign_out",
                    s.name,
                    label=s.label,
                    detail=" ".join(x for x in (a.address, detail) if x) or None,
                )
        return Ok(ok="signed_out")

    return r
