// Add-ons: where packs are found and what the ones already here do. Available lists packs the configured catalogs
// offer, each with what it does, what it adds, reaches and keeps, what its AI work would cost on the person's own
// accounts, and how to get it; Installed lists the packs this copy of the app has. Everything a catalog says is shown
// as text, and the only address that can be opened is a pack's own page, with its real domain beside it. A listed pack
// with a release the app can install has an Install button; one the app installed can be removed once it is off. Both
// need a restart before the app uses the change, and neither turns anything on.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";

import { copyPlain } from "../lib/copy";
import { day, whenText as when } from "../lib/dates";
import { usePrice, useSmallMoney } from "../lib/money";
import {
  addsLines,
  costText,
  groupByFile,
  keepsText,
  listOf,
  priceText,
  reachesLines,
  updateOffered,
  waitsForRestart,
  type Summary,
} from "../lib/packs";
import { useAddonName } from "../lib/addon-names";
import { problemText } from "../lib/problem";
import { useRestart } from "../lib/restart";
import { freshSettings, inOrder, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { ModalPanel, restoreFocus, DialogFooter } from "./ModalPanel";
import { domainOf } from "./SafeText";
import { ReadToken } from "./ReadToken";
import { AddonSecrets } from "./KeptSecrets";
import { RowMenu, type MenuAction } from "./RowMenu";
import { Skeleton } from "../ui/Skeleton";
import { DeveloperSettings } from "./DeveloperSettings";
import { Heading } from "react-aria-components";
import { Button, ButtonLink } from "../ui/Button";
import { settingsView, viewHref, type SettingsSection } from "../lib/views";
import { useSettingsSections } from "./Settings";
import { EmptyState } from "../ui/EmptyState";
import { FormField } from "../ui/FormField";
import { Actions } from "../ui/Actions";
import { RowList } from "../ui/RowList";
import { Row } from "../ui/Row";
import { StateMark, needsYou, type StateTone } from "../ui/StateMark";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { useInstallSheet } from "./AddonPermissions";
import { ConfirmRemove } from "./ConfirmRemove";
type Pack = S["PackView"];
type Feed = S["PackFeedView"];
type Installed = S["InstalledPackView"];

/** `onBack` is for a screen that opens Add-ons away from Settings; as a section of Settings it has none. */
export function Addons(props: { onBack?: () => void }) {
  const { t } = useWords();
  const { restarts } = useRestart();
  const packs = useQuery({ queryKey: ["packs"], queryFn: api.packs });
  const client = useQueryClient();
  const [removed, setRemoved] = useState<Set<string>>(() => new Set());
  // An add-on installed from the list stays in it, with its note and Restart now, until the restart it asks for has happened.
  const [kept, setKept] = useState<Set<string>>(() => new Set());
  useEffect(() => {
    setRemoved(new Set());
    setKept(new Set());
  }, [restarts]);
  const hideRemoved = (id: string) => setRemoved((current) => new Set(current).add(id));
  const keepInstalled = (id: string) => setKept((current) => new Set(current).add(id));
  return (
    <section className="panel-section" aria-labelledby="addons-title">
      <div className="heading">
        <h2 id="addons-title" tabIndex={-1} data-section-heading="">
          {t("addons.title")}
        </h2>
        {props.onBack && (
          <Button onClick={props.onBack}>
            {t("addons.back")}
          </Button>
        )}
      </div>
      <p className="hint">{t("addons.intro")}</p>
      {/* One list: every add-on, the installed ones first and marked Installed with Open, the others with Add. */}
      <Loaded query={packs}>{(view) => <Available onRefresh={() => void api.refreshPacks().then((view) => client.setQueryData(["packs"], view)).catch(() => undefined)} view={view} removed={removed} onRemove={hideRemoved} kept={kept} onKeep={keepInstalled} />}</Loaded>
      <DeveloperSettings />
    </section>
  );
}

/** Turning an add-on on or off: acts at once and reads back with Undo, then the restart question if one is needed (never a
 * restart by itself). A refusal is kept for the row to show in the server's own words. */
function useSwitch(name: string, label: string) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  /** Turns it on or off; true when that was saved. `quiet` is a turn off that is the first step of a removal: it says nothing
   * of its own and offers no Undo, which would bring back something already taken away. */
  const run = async (on: boolean, quiet = false): Promise<boolean> => {
    setBusy(true);
    setProblem("");
    try {
      // The settings as they are now, so a change made meanwhile is noticed rather than overwritten.
      const current = await freshSettings(client);
      const saved = await (on ? api.packOn(name, current.fingerprint) : api.packOff(name, current.fingerprint, quiet));
      await afterSave(saved, quiet ? { quiet: true } : { message: t(on ? "addons.switched_on" : "addons.switched_off", { name: label }), adding: label });
      // The list reads which add-ons are on from the saved settings: read it again so the row says what was just saved.
      await client.refetchQueries({ queryKey: ["packs"] });
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, problem, run };
}

/** Start again for an add-on that is on in the settings but that the app stopped (it kept failing, or what it declares
 * couldn't be used when the app started): the person's own act runs it again, or the app replaces itself in place to try
 * it, or it waits for the restart the person chooses. */
function useStartAgain(name: string, label: string) {
  const { t } = useWords();
  const client = useQueryClient();
  const { push } = useToasts();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const run = async () => {
    setBusy(true);
    setProblem("");
    try {
      const done = await api.startAgainPack(name);
      push({ message: t(done.running ? "queue.addon_off.started" : done.applying ? "queue.addon_off.applying" : "queue.addon_off.after_restart", { name: label }) });
      await client.refetchQueries({ queryKey: ["packs"] });
      void client.invalidateQueries({ queryKey: ["queue"] });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  return { busy, problem, run };
}

/** Installing, updating or removing an add-on from the screen: acts at once, then the row says a restart is needed until
 * the app has restarted. A refusal is kept for the row to show in the server's own words; `note` is what the row says
 * after a success. */
export function usePackChange(
  packId: string,
  name: string,
  focusRow: () => void,
  nameOf: (id: string) => string = (id) => id,
  onRemoved?: () => void,
  onInstalled?: () => void,
  /** The version an install puts in place of the one here, when it is an update. */
  updateTo?: string,
) {
  const { t } = useWords();
  const client = useQueryClient();
  const { push } = useToasts();
  const [busy, setBusy] = useState<"install" | "remove" | null>(null);
  const [problem, setProblem] = useState("");
  // The refusal says a read token for the release's host would fix it: the row asks for one in place.
  const [needsToken, setNeedsToken] = useState(false);
  const [tokenSaved, setTokenSaved] = useState(false);
  const restartApi = useRestart();
  const restarts = restartApi.restarts;
  // What was done, and how many restarts had happened by then: once another has, the restart it asked for is over.
  // `applying`: the app is putting the change in place by itself, and the waiting notice says so, so the row asks nothing.
  const [last, setLast] = useState<{ what: "installed" | "removed"; at: number; applying: boolean; version?: string } | null>(null);
  const done = last && last.at === restarts ? last.what : null;
  useEffect(() => {
    if (last && last.at !== restarts) {
      setLast(null);
      void client.invalidateQueries({ queryKey: ["packs"] });
      void client.invalidateQueries({ queryKey: ["status"] });
    }
  }, [last, restarts, client]);
  const run = async (what: "install" | "remove") => {
    const version = what === "install" ? updateTo : undefined;
    setBusy(what);
    setProblem("");
    setNeedsToken(false);
    setTokenSaved(false);
    try {
      const result = await (what === "install" ? api.installPack : api.removePack)(packId);
      if (what === "remove") onRemoved?.();
      else onInstalled?.();
      if (result.file_kept) {
        // Only this add-on went: the file stays while others of the same file use it, and nothing needs a restart.
        push({ message: t("addons.removed_kept_note", { name, others: (result.still_used_by ?? []).map(nameOf).join(", ") }) });
      } else {
        setLast({ what: what === "install" ? "installed" : "removed", at: restarts, applying: Boolean(result.applying), version });
        if (result.applying) restartApi.begin(name, version ? { id: packId, version } : undefined);
      }
      await Promise.all([
        client.invalidateQueries({ queryKey: ["packs"] }),
        client.invalidateQueries({ queryKey: ["status"] }),
      ]);
      focusRow();
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      setNeedsToken(err instanceof ApiError && err.needs === "read-token");
    } finally {
      setBusy(null);
    }
  };
  return {
    busy,
    problem,
    needsToken,
    tokenSaved,
    /** The token is kept: the refusal is over, and Install can be pressed again. */
    gotToken: () => {
      setNeedsToken(false);
      setProblem("");
      setTokenSaved(true);
    },
    note: done && !last?.applying ? (last?.version ? t("addons.updated_note", { name, version: last.version }) : t(done === "installed" ? "addons.installed_note" : "addons.removed_note", { name })) : "",
    installed: done === "installed",
    install: () => run("install"),
    remove: () => run("remove"),
  };
}

/** What a row says once an install or removal needs the restart, with the same Restart now the other rows have. */
function RestartLine(props: { text: string }) {
  return (
    <p className="hint pack-restart" role="status">
      {props.text}
      <RestartNowButton />
    </p>
  );
}

/** The row's own Restart now, offered whenever the app can restart itself. Asking is the person's choice: nothing
 * restarts until it is pressed. */
export function RestartNowButton() {
  const { t } = useWords();
  const restart = useRestart();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  if (!status.data?.can_restart) return null;
  return (
    <>
      {" "}
      <Button variant="quiet" size="sm" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
        {t("restart.now")}
      </Button>
    </>
  );
}

/** An installed add-on's switch: Turn on when it is off, Turn off when it is on. */
function SwitchButton(props: { on: boolean; label: string; busy: boolean; id?: string; onRun: () => void }) {
  const { t } = useWords();
  return (
    <Button
      id={props.id}
      disabled={props.busy}
      aria-label={t(props.on ? "addons.switch_off_named" : "addons.switch_on_named", { name: props.label })}
      onClick={props.onRun}
    >
      {t(props.on ? "addons.switch_off" : "addons.switch_on")}
    </Button>
  );
}

/** An installed add-on's one primary action: its own page in Settings when it has one, and otherwise its details, opened in place.
 * `second` while an update is the primary one. */
function OpenAddon(props: { name: string; label: string; page: boolean; onDetails: () => void; id?: string; second?: boolean }) {
  const { t } = useWords();
  const look = props.second ? {} : ({ variant: "primary", "data-key": "primary" } as const);
  const label = t("addons.open_named", { name: props.label });
  return props.page ? (
    <ButtonLink {...look} id={props.id} aria-label={label} href={viewHref(settingsView(`addon/${props.name}` as SettingsSection))}>
      {t("addons.open")}
    </ButtonLink>
  ) : (
    <Button {...look} id={props.id} aria-label={label} onClick={props.onDetails}>
      {t("addons.open")}
    </Button>
  );
}

/** Where the update of one release file stands: the version here and the newer one, whether it is on offer, and whether it
 * is being put in place now (from this row or from Today), which lasts until the new version runs. */
function useUpdate(packs: Pack[], installing: boolean) {
  const restart = useRestart();
  const one = packs.find((p) => updateOffered(p) || !!p.waiting_version);
  const offered = one !== undefined && updateOffered(one);
  const swapping = restart.waiting && packs.some((p) => p.id === restart.updating?.id);
  return { offered, updating: one !== undefined && ((installing && offered) || swapping), from: one?.installed_version ?? "", to: (offered ? one.version : one?.waiting_version) || one?.version || "" };
}

/** The update as a row's main button: Update, or how to get it when the app can't install it itself. */
function UpdateButton(props: { update: ReturnType<typeof useUpdate>; name: string; installable: boolean; busy: boolean; id: string; onInstall: () => void; onGet: () => void }) {
  const { t } = useWords();
  const { update } = props;
  if (update.updating)
    return (
      <Button variant="primary" id={props.id} data-key="primary" loading disabled>
        {t("addons.updating")}
      </Button>
    );
  if (!update.offered) return null;
  return props.installable ? (
    <Button variant="primary" id={props.id} data-key="primary" disabled={props.busy} aria-label={t("addons.update_named", { name: props.name, version: update.to })} onClick={props.onInstall}>
      {t("addons.update_now")}
    </Button>
  ) : (
    <Button variant="primary" id={props.id} data-key="primary" aria-label={t("addons.get_update_named", { name: props.name })} onClick={props.onGet}>
      {t("addons.get_update")}
    </Button>
  );
}

/** Which version the update goes from and to, in sight on the row, and that it is under way while it is. One that is on this
 * computer and waits for the person's restart says so with Restart now, unless the row already does. */
function UpdateLine(props: { update: ReturnType<typeof useUpdate>; name: string; said: boolean }) {
  const { t } = useWords();
  const { update } = props;
  if (update.updating)
    return (
      <p className="pack-update" role="status">
        {t("addons.updating_line", { from: update.from, version: update.to })}
      </p>
    );
  if (update.offered) return props.said ? null : <p className="pack-update">{t("addons.update", { from: update.from, to: update.to })}</p>;
  return update.to && !props.said ? <RestartLine text={t("addons.updated_note", { name: props.name, version: update.to })} /> : null;
}

/** Opens a row's details in place, for an add-on that has no page of its own. */
function useDetails() {
  const ref = useRef<HTMLDetailsElement>(null);
  return {
    ref,
    show: () => {
      if (ref.current) ref.current.open = true;
      ref.current?.scrollIntoView?.({ block: "nearest" });
    },
  };
}

function Loaded(props: {
  query: { isPending: boolean; isError: boolean; error: unknown; errorUpdateCount?: number; data: S["PacksView"] | undefined; refetch: () => unknown };
  children: (view: S["PacksView"]) => ReactNode;
}) {
  const { t } = useWords();
  const { query } = props;
  const failure = useLoadFailure(query);
  if (!failure.failed && query.isPending) return <Skeleton />;
  if (failure.failed || !query.data) {
    return (
      <LoadFailed message={t("addons.load_failed")} onRetry={() => void query.refetch()} />
    );
  }
  return <>{props.children(query.data)}</>;
}

/** Why the list of add-ons to get is empty, in words, or null when it holds some. */
export function emptyReason(view: S["PacksView"], t: (key: string, params?: Record<string, string | number>) => string): string | null {
  if (!view.enabled) return t("addons.off");
  if (view.feeds.length === 0) return t("addons.no_catalog");
  if (view.available.length > 0) return view.available.every((pack) => pack.installed_version != null && !updateOffered(pack)) ? t("addons.all_current") : null;
  // A catalog that couldn't be read is not an empty one: say so, and the reason is listed below.
  return view.feeds.every((feed) => feed.error) ? t("addons.no_packs_failed", { reason: view.feeds[0]?.error ?? "" }).trim() : t("addons.no_packs");
}

function Available(props: { onRefresh: () => void; view: S["PacksView"]; removed: ReadonlySet<string>; onRemove: (id: string) => void; kept: ReadonlySet<string>; onKeep: (id: string) => void }) {
  const { t } = useWords();
  const { view } = props;
  // An installed add-on is its own row from what is installed; one with an update on offer or in hand, or one just installed from this list
  // and waiting for its restart, keeps the catalog's row, so the row they acted on does not vanish.
  const available = view.available.filter((pack) => !props.removed.has(pack.id) && (!view.installed.some((i) => i.name === pack.id) || updateOffered(pack) || !!pack.waiting_version || props.kept.has(pack.id)));
  // The installed add-ons that no row of the catalog stands for are listed from what is installed, first.
  const shownIds = new Set(available.map((p) => p.id));
  const installedOnly = view.installed.filter((i) => !props.removed.has(i.name) && !shownIds.has(i.name));
  const [getting, setGetting] = useState<number | null>(null);
  const { listed } = useSettingsSections();
  const pageOf = (name: string) => listed.includes(`addon/${name}`);
  const empty = available.length === 0 ? emptyReason(view, t) : null;
  const failed = !!empty && view.enabled && view.feeds.length > 0 && available.length === 0 && view.feeds.every((feed) => feed.error);
  const nothing = installedOnly.length === 0 && available.length === 0;
  return (
    <div className="addons-body">
      {failed && (
        // Nothing could be read: one failed card with its one Try again, and the reason in its own words.
        <LoadFailed message={empty} onRetry={props.onRefresh} />
      )}
      {!failed && nothing && <EmptyState text={empty ?? t("addons.installed.empty")} />}
      {!failed && !nothing && empty && <p className="hint">{empty}</p>}
      {!nothing && (
        <RowList>
          {installedOnly.length > 0 && <InstalledList items={installedOnly} removed={props.removed} onRemove={props.onRemove} pageOf={pageOf} />}
          {groupByFile(available).map((slots) =>
            slots.length === 1 ? (
              <PackRow
                key={`${slots[0].item.id}-${slots[0].index}`}
                pack={slots[0].item}
                index={slots[0].index}
                restartNeeded={restartNeeded(slots[0].item, view.installed)}
                stoppedBecause={stoppedBecause(slots[0].item, view.installed)}
                pageOf={pageOf}
                onGet={() => setGetting(slots[0].index)}
                onRemoved={() => props.onRemove(slots[0].item.id)}
                onInstalled={() => props.onKeep(slots[0].item.id)}
              />
            ) : (
              <PackGroup
                key={`group-${slots[0].index}`}
                slots={slots.map((slot) => ({ pack: slot.item, index: slot.index }))}
                installed={view.installed}
                nameOf={(id) => available.find((p) => p.id === id)?.name ?? id}
                onGet={(i) => setGetting(i)}
                onRemove={props.onRemove}
                onKeep={props.onKeep}
                pageOf={pageOf}
              />
            ),
          )}
        </RowList>
      )}
      {view.enabled && view.feeds.length === 0 && <AddCatalog first />}
      {view.enabled && view.feeds.length > 0 && (
        // The catalogs themselves are rarely touched, so they are folded, under a name of their own: More settings is the fold after it.
        <details className="more-options" data-pack-catalog="">
          <summary>{t("addons.catalog_fold")}</summary>
          <Catalog feeds={view.feeds} oneRetry={available.length === 0 && view.feeds.every((feed) => feed.error)} />
        </details>
      )}
      {getting !== null && available[getting] && (
        <GetIt
          pack={available[getting]}
          onClose={() => {
            const index = getting;
            setGetting(null);
            restoreFocus(() => document.getElementById(`pack-get-${index}`) ?? document.getElementById(`pack-row-${index}`));
          }}
        />
      )}
    </div>
  );
}

/** What a pack adds, reaches and keeps, as three short labelled lists. Used by every row. */
/** Removing an add-on asks first: what goes, and what stays (the backup is made first, and its sign-ins and settings stay). */
function ConfirmAddonRemove(props: { name: string; on: boolean; busy: boolean; onGo: () => void; onCancel: () => void }) {
  const { t } = useWords();
  return (
    <ConfirmRemove title={t("addons.remove_title", { name: props.name })} go={t("addons.remove_go")} busy={props.busy} onGo={props.onGo} onCancel={props.onCancel}>
      <p>{t(props.on ? "addons.remove_text_on" : "addons.remove_text", { name: props.name })}</p>
    </ConfirmRemove>
  );
}

function WhatLines(props: { what: Summary; base: string }) {
  const { t, tn } = useWords();
  const adds = addsLines(props.what.adds, t, tn);
  const reaches = reachesLines(props.what.reaches, t);
  const part = (key: string, label: string, body: ReactNode) => (
    <div className="pack-part">
      <p className="what" id={`${props.base}-${key}`}>
        {label}
      </p>
      {body}
    </div>
  );
  const list = (key: string, items: string[]) => (
    <ul className="plain-list" aria-labelledby={`${props.base}-${key}`}>
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
  return (
    <div className="pack-what">
      {part("adds", t("addons.adds"), list("adds", adds.length ? adds : [t("addons.adds.nothing")]))}
      {part("reaches", t("addons.reaches"), list("reaches", reaches))}
      {part("keeps", t("addons.keeps"), <p>{keepsText(props.what.keeps, t)}</p>)}
    </div>
  );
}

/** `group` is set when the row is one of several add-ons that come in one file: the group's row says who made it and
 * what it costs, and installs the file, so this row keeps its own state, what it adds, reaches and keeps, and its own
 * switch, and installs only to bring back an add-on removed while the file stayed. */
function PackRow(props: {
  pack: Pack;
  index: number;
  restartNeeded: boolean;
  /** Set when the add-on is on but the app stopped it: why, for the row to say beside Start again. */
  stoppedBecause?: string | null;
  pageOf?: (name: string) => boolean;
  onGet: () => void;
  onRemoved: () => void;
  onInstalled?: () => void;
  group?: { anyInstalled: boolean; nameOf: (id: string) => string };
}) {
  const { t } = useWords();
  const price = usePrice();
  const small = useSmallMoney();
  const { pack, index } = props;
  const base = `pack-${index}`;
  const installed = pack.installed_version != null;
  const update = updateOffered(pack);
  const amount = (value: number, currency: string) => price(value, currency);
  const compat = pack.compatible === true ? t("addons.compatible.yes") : pack.compatible === false ? t("addons.compatible.no") : "";
  const facts = [
    t(pack.maintainers ? "addons.by_maintainers" : "addons.third_party"),
    pack.publisher,
    // A catalog states the date as stored; any other wording it gives is shown as it is.
    pack.updated ? t("addons.updated", { updated: /^\d{4}-\d{2}-\d{2}$/.test(pack.updated) ? day(pack.updated) : pack.updated }) : "",
    compat,
  ].filter(Boolean);
  const safeHomepage = pack.homepage && pack.homepage_domain && domainOf(pack.homepage) ? pack.homepage : null;
  const size = (n: number) => n.toLocaleString();
  const power = useSwitch(pack.id, pack.name);
  const again = useStartAgain(pack.id, pack.name);
  const stopped = installed && props.stoppedBecause != null;
  const opening = useDetails();
  const change = usePackChange(
    pack.id,
    pack.name,
    () => restoreFocus(() => document.getElementById(`pack-row-${index}`) ?? document.getElementById("addons-title")),
    props.group?.nameOf,
    props.onRemoved,
    props.onInstalled,
    update ? pack.version : undefined,
  );
  // In a group the file's own row carries the update.
  const upgrade = useUpdate(props.group ? [] : [pack], change.busy === "install");
  const problem = change.problem || power.problem || again.problem;
  const installSheet = useInstallSheet([pack], () => void change.install());
  const [confirming, setConfirming] = useState(false);
  // In a group, the file is installed from the group's row; this row offers it only once the others are installed.
  const offerInstall = !props.group || props.group.anyInstalled;

  const actions: MenuAction[] = [];
  if (stopped) {
    actions.push({ id: "turn-off", label: t("addons.switch_off"), run: () => void power.run(false) });
  }
  // Every installed add-on can be removed from here; one that is on is turned off as part of it.
  if (installed && pack.removable) {
    actions.push({ id: "remove", danger: true, label: t("addons.remove"), run: () => setConfirming(true) });
  }
  if (safeHomepage) {
    actions.push({
      id: "homepage",
      label: t("addons.homepage_named", { domain: pack.homepage_domain ?? "" }),
      href: safeHomepage,
    });
  }
  // An add-on's state is a dot and a word in its meta; one that waits for a restart is a warning, with its edge and tint.
  const stateTone: StateTone = !installed ? "neutral" : props.restartNeeded || stopped ? "warn" : pack.enabled ? "ok" : "neutral";
  const stateWord = t(!installed ? "addons.pill.not_installed" : props.restartNeeded ? "addons.pill.restart" : stopped ? "addons.pill.stopped" : pack.enabled ? "addons.pill.on" : "addons.pill.off");
  const details = [
    !props.group && <p key="facts" className="hint">{facts.join(" · ")}</p>,
    !props.group && <p key="price" className="hint">{priceText(pack.price, amount, t)}</p>,
    pack.unsigned && <p key="unsigned" className="hint">{t("addons.unsigned")}</p>,
  ];
  return (
    <Row id={`pack-row-${index}`} aria-labelledby={`${base}-name`} title={pack.name} titleId={`${base}-name`} state={needsYou(stateTone) ? stateTone : undefined} meta={
        <>
          <StateMark tone={stateTone}>{installed ? t("addons.pill.installed_state", { state: stateWord }) : stateWord}</StateMark>
          {!installed && offerInstall && ` · ${t("addons.install_needs_restart")}`}
        </>
      } actions={<>{!installed && pack.installable && !change.installed && offerInstall && (
            <Button variant="primary"
              id={`pack-install-${index}`}
              data-key="primary"
              disabled={change.busy !== null}
              aria-label={t("addons.install_named", { name: pack.name })}
              onClick={(e) => {
                const button = e.currentTarget;
                installSheet.ask(() => button);
              }}
            >
              {t(change.busy === "install" ? "addons.installing" : "addons.install")}
            </Button>
          )}
          {!installed && !pack.installable && offerInstall && (
            <Button variant="primary"
              id={`pack-get-${index}`}
              data-key="primary"
              aria-label={t("addons.get_named", { name: pack.name })}
              onClick={props.onGet}
            >
              {t("addons.get")}
            </Button>
          )}
          <UpdateButton update={upgrade} name={pack.name} installable={pack.installable === true && !change.installed} busy={change.busy !== null} id={`pack-update-${index}`} onInstall={() => void change.install()} onGet={props.onGet} />
          {installed && (
            <OpenAddon name={pack.id} label={pack.name} page={props.pageOf?.(pack.id) ?? false} onDetails={opening.show} second={upgrade.offered || upgrade.updating} />
          )}
          {installed && !pack.enabled && (
            <SwitchButton on={false} label={pack.name} busy={power.busy} id={`pack-switch-${index}`} onRun={() => void power.run(true)} />
          )}
          {stopped && (
            <Button disabled={again.busy || power.busy} loading={again.busy} aria-label={t("queue.addon_off.run_named", { name: pack.name })} onClick={() => void again.run()}>
              {t("queue.addon_off.run")}
            </Button>
          )}
          <RowMenu label={pack.name} actions={actions} /></>}>
<UpdateLine update={upgrade} name={pack.name} said={!!change.note} />
{pack.summary && <p className="pack-summary">{pack.summary}</p>}
{stopped && props.stoppedBecause && <p className="hint">{t("addons.state.because", { reason: props.stoppedBecause })}</p>}
{installSheet.sheet}
{installed && props.restartNeeded && !change.note && (
            <p className="hint" id={`${base}-state`}>
              {t("addons.state.restart_version", { version: pack.installed_version ?? "" })}
              <RestartNowButton />
            </p>
          )}
{change.note && <RestartLine text={change.note} />}
{problem && (
            <p className="problem-note" role="alert">
              {problem}
            </p>
          )}
{change.needsToken && pack.release_host && (
            <ReadToken pack={pack} base={base} host={pack.release_host} onSaved={change.gotToken} />
          )}
{change.tokenSaved && (
            <p className="hint" role="status">
              {t("addons.token.saved_note")}
            </p>
          )}
<details ref={opening.ref} className="more-options" data-pack-details="">
<summary>{t("addons.details")}</summary>
{details}
<WhatLines what={pack.what} base={base} />
{(pack.libraries ?? []).length > 0 && (
            <div className="pack-part">
              <p className="what" id={`${base}-libraries`}>
                {t("addons.libraries")}
              </p>
              <ul className="plain-list" aria-labelledby={`${base}-libraries`}>
                {(pack.libraries ?? []).map((lib) => (
                  <li key={lib.name}>{t("addons.library_line", { name: lib.name, version: lib.version })}</li>
                ))}
              </ul>
              <p className="hint">{t("addons.libraries_hint")}</p>
            </div>
          )}
{!installed && pack.library_problem && <p className="problem-note">{pack.library_problem}</p>}
{pack.costs.length > 0 && (
            <div className="pack-part">
              <p className="what" id={`${base}-costs`}>
                {t("addons.costs")}
              </p>
              <ul className="plain-list" aria-labelledby={`${base}-costs`}>
                {pack.costs.map((cost, i) => (
                  <li key={`${cost.label}-${i}`}>{costText(cost, t, small, size)}</li>
                ))}
              </ul>
              <p className="hint">{t("addons.costs_hint")}</p>
            </div>
          )}
{installed && !props.restartNeeded && (
            <p className="hint" id={`${base}-state-plain`}>
              {t(pack.enabled ? "addons.state.on_version" : "addons.state.off_version", { version: pack.installed_version ?? "" })}
            </p>
          )}
{installed && pack.enabled && pack.signed_in != null && (
            <p className="hint">{t(pack.signed_in ? "addons.signed_in" : "addons.not_signed_in")}</p>
          )}
{safeHomepage && (
            <span className="hint">{t("addons.homepage_line", { domain: pack.homepage_domain ?? "" })}</span>
          )}
</details>
{confirming && (
            <ConfirmAddonRemove
              name={pack.name}
              on={pack.enabled === true}
              busy={change.busy === "remove" || power.busy}
              onGo={() => {
                setConfirming(false);
                void (async () => {
                  // One that is on is turned off first (saying nothing of its own); if that is refused the row says why and nothing is removed.
                  if (pack.enabled && !(await power.run(false, true))) return;
                  await change.remove();
                })();
              }}
              onCancel={() => setConfirming(false)}
            />
          )}
</Row>
  );
}

/** Add-ons that come in one file, as one row: who made it and what it costs once, the file installed with one button,
 * and under it each add-on with its own state (installed, on or off, signed in or not), its own switch and its own
 * Remove, which takes only that one away while the others still use the file. */
function PackGroup(props: {
  slots: { pack: Pack; index: number }[];
  installed: Installed[];
  nameOf: (id: string) => string;
  onGet: (index: number) => void;
  onRemove: (id: string) => void;
  onKeep: (id: string) => void;
  pageOf?: (name: string) => boolean;
}) {
  const { t } = useWords();
  const price = usePrice();
  const { slots } = props;
  const first = slots[0];
  const names = slots.map((s) => s.pack.name);
  const base = `pack-group-${first.index}`;
  const anyInstalled = slots.some((s) => s.pack.installed_version != null);
  const offered = slots.find((s) => updateOffered(s.pack))?.pack;
  const together = listOf(names, t("addons.group.and"));
  const change = usePackChange(
    first.pack.id,
    offered ? together : names.join(", "),
    () => restoreFocus(() => document.getElementById(`${base}-row`)),
    undefined,
    undefined,
    () => slots.forEach((slot) => props.onKeep(slot.pack.id)),
    offered?.version,
  );
  const upgrade = useUpdate(slots.map((s) => s.pack), change.busy === "install");
  const installSheet = useInstallSheet(slots.map((s) => s.pack), () => void change.install());
  const amount = (value: number, currency: string) => price(value, currency);
  const pack = first.pack;
  const facts = [
    t(pack.maintainers ? "addons.by_maintainers" : "addons.third_party"),
    pack.publisher,
    pack.updated ? t("addons.updated", { updated: /^\d{4}-\d{2}-\d{2}$/.test(pack.updated) ? day(pack.updated) : pack.updated }) : "",
  ].filter(Boolean);
  return (
    <Row id={`${base}-row`} aria-labelledby={`${base}-name`} title={<>{t("addons.group.title", { names: together })}</>} titleId={`${base}-name`} metaLines={[facts.join(" · "), priceText(pack.price, amount, t)]} actions={<>{!anyInstalled && pack.installable && !change.installed && (
            <Button variant="primary"
              id={`${base}-install`}
              data-key="primary"
              disabled={change.busy !== null}
              aria-label={t("addons.install_named", { name: names.join(", ") })}
              onClick={(e) => {
                const button = e.currentTarget;
                installSheet.ask(() => button);
              }}
            >
              {t(change.busy === "install" ? "addons.installing" : "addons.install")}
            </Button>
          )}
          {!anyInstalled && !pack.installable && (
            <Button variant="primary"
              id={`${base}-get`}
              data-key="primary"
              aria-label={t("addons.get_named", { name: names.join(", ") })}
              onClick={() => props.onGet(first.index)}
            >
              {t("addons.get")}
            </Button>
          )}
          <UpdateButton update={upgrade} name={together} installable={pack.installable === true && !change.installed} busy={change.busy !== null} id={`${base}-update`} onInstall={() => void change.install()} onGet={() => props.onGet(first.index)} /></>}>
{installSheet.sheet}
<UpdateLine update={upgrade} name={together} said={!!change.note} />
<p className="hint">{t("addons.group.one_file", { n: slots.length })}</p>
<p className="what" id={`${base}-includes`}>
            {t("addons.group.includes", { names: names.join(", ") })}
          </p>
{change.problem && (
            <p className="problem-note" role="alert">
              {change.problem}
            </p>
          )}
{change.needsToken && pack.release_host && (
            <ReadToken pack={pack} base={base} host={pack.release_host} onSaved={change.gotToken} />
          )}
{change.tokenSaved && (
            <p className="hint" role="status">
              {t("addons.token.saved_note")}
            </p>
          )}
{change.note && <RestartLine text={change.note} />}
<RowList aria-labelledby={`${base}-includes`}>
            {slots.map((slot) => (
              <PackRow
                key={`${slot.pack.id}-${slot.index}`}
                pack={slot.pack}
                index={slot.index}
                restartNeeded={restartNeeded(slot.pack, props.installed)}
                stoppedBecause={stoppedBecause(slot.pack, props.installed)}
                pageOf={props.pageOf}
                onGet={() => props.onGet(slot.index)}
                onRemoved={() => props.onRemove(slot.pack.id)}
                onInstalled={() => props.onKeep(slot.pack.id)}
                group={{ anyInstalled, nameOf: props.nameOf }}
              />
            ))}
          </RowList>
</Row>
  );
}

/** How to get a pack: the publisher's install text as something to copy. */
function GetIt(props: { pack: Pack; onClose: () => void }) {
  const { t } = useWords();
  const { pack } = props;
  const titleId = useId();
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t("addons.get_title", { name: pack.name })}
      </Heading>
      <div className="get-it">
        <p>{pack.install ? t("addons.install_intro") : t("addons.install_none")}</p>
        {pack.install && <CopyLine text={pack.install} label={t("addons.copy_install")} />}
        {pack.install && <p className="hint">{t("addons.install_check")}</p>}
      </div>
      <DialogFooter>
        <Button variant="primary" onClick={props.onClose}>
          {t("action.close")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

function CopyLine(props: { text: string; label: string }) {
  const { t } = useWords();
  const { push } = useToasts();
  const [blocked, setBlocked] = useState(false);
  const copy = async () => {
    if ((await copyPlain(props.text)) === "blocked") {
      setBlocked(true);
      return;
    }
    setBlocked(false);
    push({ message: t("addons.copied") });
  };
  return (
    <div className="copy-line">
      <div className="copy-row">
        <code className="command">{props.text}</code>
        <Button aria-label={props.label} onClick={() => void copy()}>
          {t("addons.copy")}
        </Button>
      </div>
      {blocked && (
        <p className="problem-note" role="alert">
          {t("addons.copy_blocked")}
        </p>
      )}
    </div>
  );
}

/** Where a catalog address is read from, for a message: its host, or the address itself when it isn't one. */
const hostOf = (address: string) => {
  try {
    return new URL(address).hostname || address;
  } catch {
    return address;
  }
};

/** The form that lists a catalog by its address: shown in place when none is listed, and from "Add another catalog". */
function AddCatalog(props: { first?: boolean; onDone?: () => void }) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const id = useId();
  const [address, setAddress] = useState("");
  const [own, setOwn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const add = async () => {
    setBusy(true);
    setProblem("");
    try {
      const saved = await inOrder(async () => api.addCatalog(address.trim(), await fingerprint(), own));
      // The catalog is read at once, so its add-ons are listed when the form goes.
      client.setQueryData(["packs"], await api.refreshPacks());
      await afterSave(saved, { message: t("addons.catalog_added", { domain: hostOf(address.trim()) }) });
      props.onDone?.();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      setBusy(false);
    }
  };
  return (
    <form
      className="panel catalog-add"
      aria-labelledby={`${id}-title`}
      onSubmit={(e) => {
        e.preventDefault();
        if (address.trim() && !busy) void add();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && props.onDone) props.onDone();
      }}
    >
      <h3 id={`${id}-title`}>{t("addons.catalog_add_title")}</h3>
      <FormField id={`${id}-address`} label={t("addons.catalog_address")}>
        <input
          id={`${id}-address`}
          type="text"
          inputMode="url"
          autoComplete="off"
          autoFocus={!props.first}
          value={address}
          disabled={busy}
          aria-describedby={`${id}-hint`}
          onChange={(e) => setAddress(e.target.value)}
        />
        <p className="hint" id={`${id}-hint`}>
          {t("addons.catalog_address_hint")}
        </p>
      </FormField>
      <label className="check-line" htmlFor={`${id}-own`}>
        <input id={`${id}-own`} type="checkbox" checked={own} disabled={busy} aria-describedby={`${id}-own-hint`} onChange={(e) => setOwn(e.target.checked)} />
        <span>{t("addons.catalog_own")}</span>
      </label>
      <p className="hint" id={`${id}-own-hint`}>
        {t("addons.catalog_own_hint")}
      </p>
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <Actions align="end">
        {!props.first && props.onDone && (
          <Button variant="quiet" onClick={props.onDone}>
            {t("action.cancel")}
          </Button>
        )}
        <Button variant="primary" type="submit" disabled={!address.trim() || busy}>
          {t(busy ? "addons.catalog_adding" : "addons.catalog_add")}
        </Button>
      </Actions>
    </form>
  );
}

/** `oneRetry`: nothing could be read, so the warning above already says why and each catalog line leaves its reason out. */
function Catalog(props: { feeds: Feed[]; oneRetry?: boolean }) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState("");
  const addButton = useRef<HTMLButtonElement>(null);
  const take = async (feed: Feed) => {
    const address = feed.address;
    if (!address) return;
    setBusy(true);
    setProblem("");
    try {
      const saved = await inOrder(async () => api.removeCatalog(address, await fingerprint()));
      client.setQueryData(["packs"], await api.refreshPacks());
      await afterSave(saved, { message: t("addons.catalog_removed", { domain: feed.domain }) });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
    setBusy(false);
  };
  const refresh = async () => {
    setBusy(true);
    setProblem("");
    try {
      client.setQueryData(["packs"], await api.refreshPacks());
    } catch (err) {
      setProblem(problemText(err, t));
    }
    setBusy(false);
  };
  return (
    <section className="catalog" aria-labelledby="catalog-title">
      <div className="heading">
        <h3 id="catalog-title">{t("addons.catalog")}</h3>
        {!props.oneRetry && (
          <Button disabled={busy} onClick={() => void refresh()}>
            {t(busy ? "addons.refreshing" : "addons.refresh")}
          </Button>
        )}
      </div>
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <ul className="catalog-list">
        {props.feeds.map((feed, i) => (
          <FeedLine key={`${feed.domain}-${i}`} feed={feed} busy={busy} reasonShown={props.oneRetry} onRemove={() => void take(feed)} />
        ))}
      </ul>
      {adding ? (
        <AddCatalog
          onDone={() => {
            setAdding(false);
            restoreFocus(() => addButton.current);
          }}
        />
      ) : (
        <Button variant="quiet" className="catalog-more" ref={addButton} onClick={() => setAdding(true)}>
          {t("addons.catalog_add_another")}
        </Button>
      )}
    </section>
  );
}

/** The addresses of this computer itself, which a person reads as "on this computer", never as a number. */
const LOOPBACK = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

function FeedLine(props: { feed: Feed; busy: boolean; reasonShown?: boolean; onRemove: () => void }) {
  const { t, tn } = useWords();
  const feed = { ...props.feed, domain: LOOPBACK.has(props.feed.domain) ? t("addons.feed.here") : props.feed.domain };
  const read = feed.read_at ? when(feed.read_at) : "";
  // The app's own catalog is named for the app and never by its address; one the person added keeps its domain.
  const app = t("app.name");
  const line = feed.own
    ? read
      ? t("addons.feed.own", { app, when: read })
      : t("addons.feed.own_never", { app })
    : read
      ? t("addons.feed.read", { domain: feed.domain, when: read })
      : t("addons.feed.never", { domain: feed.domain });
  return (
    <li className="feed">
      <span className="hint">{line}</span>
      {feed.removable && (
        <Button variant="quiet" size="sm" disabled={props.busy} aria-label={t("addons.catalog_remove_named", { domain: feed.domain })} onClick={props.onRemove}>
          {t("addons.catalog_remove")}
        </Button>
      )}
      {feed.error && !props.reasonShown && <p className="problem-note">{t("addons.feed.error", { error: feed.error })}</p>}
      {feed.notes.length > 0 && (
        <details className="feed-notes">
          <summary>{tn("addons.feed.notes", feed.notes.length)}</summary>
          <ul className="plain-list">
            {feed.notes.map((note, i) => (
              <li key={i}>{note}</li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

/** The same for a pack in the Available list, read from the installed add-on of that name. */
const restartNeeded = (pack: Pack, installed: Installed[]) => {
  const running = installed.find((i) => i.name === pack.id);
  return pack.enabled && running !== undefined && waitsForRestart(running);
};

/** Why an add-on that is on in the settings was stopped by the app, or null when it runs or waits for a restart. */
const stoppedBecause = (pack: Pack, installed: Installed[]): string | null => {
  const running = installed.find((i) => i.name === pack.id);
  return pack.enabled && running !== undefined && running.enabled && running.state === "disabled" && !waitsForRestart(running) ? (running.reason ?? "") : null;
};

/** The installed add-ons' rows, to sit in the one list of add-ons. */
function InstalledList(props: { items: Installed[]; removed: ReadonlySet<string>; onRemove: (id: string) => void; pageOf: (name: string) => boolean }) {
  const items = props.items.filter((item) => !props.removed.has(item.name));
  return (
    <>
      {groupByFile(items).map((slots) =>
        slots.length === 1 ? (
          <InstalledRow
            key={`${slots[0].item.name}-${slots[0].index}`}
            item={slots[0].item}
            index={slots[0].index}
            page={props.pageOf(slots[0].item.name)}
            onRemoved={() => props.onRemove(slots[0].item.name)}
          />
        ) : (
          <InstalledGroup key={`group-${slots[0].index}`} slots={slots} onRemove={props.onRemove} pageOf={props.pageOf} />
        ),
      )}
    </>
  );
}

/** Installed add-ons that come in one file, as one row with each one's own state, switch and Remove under it. */
function InstalledGroup(props: { slots: { item: Installed; index: number }[]; onRemove: (id: string) => void; pageOf: (name: string) => boolean }) {
  const { t } = useWords();
  const nameOf = useAddonName();
  const names = props.slots.map((s) => nameOf(s.item.name));
  const base = `installed-group-${props.slots[0].index}`;
  return (
    <Row
      id={`${base}-row`}
      aria-labelledby={`${base}-name`}
      title={t("addons.group.title", { names: listOf(names, t("addons.group.and")) })}
      titleId={`${base}-name`}
    >
      <p className="hint">{t("addons.group.one_file", { n: names.length })}</p>
      <p className="what" id={`${base}-includes`}>
        {t("addons.group.includes", { names: names.join(", ") })}
      </p>
      <RowList aria-labelledby={`${base}-includes`}>
        {props.slots.map((slot) => (
          <InstalledRow
            key={`${slot.item.name}-${slot.index}`}
            item={slot.item}
            index={slot.index}
            page={props.pageOf(slot.item.name)}
            onRemoved={() => props.onRemove(slot.item.name)}
          />
        ))}
      </RowList>
    </Row>
  );
}

function InstalledRow(props: { item: Installed; index: number; page: boolean; onRemoved: () => void }) {
  const { t } = useWords();
  const { item } = props;
  const nameOf = useAddonName();
  const name = nameOf(item.name);
  const base = `installed-${props.index}`;
  const power = useSwitch(item.name, name);
  const again = useStartAgain(item.name, name);
  const details = useDetails();
  const change = usePackChange(
    item.name,
    name,
    () => restoreFocus(() => document.getElementById(`${base}-row`) ?? document.getElementById("addons-title")),
    nameOf,
    props.onRemoved,
  );
  const problem = change.problem || power.problem || again.problem;
  const actions: MenuAction[] = [];
  const [confirming, setConfirming] = useState(false);
  const isOn = item.enabled;
  const pending = waitsForRestart(item);
  // On in the settings but stopped by the app: the row offers Start again, never a Turn off beside an Off mark; turning
  // it off stays in the menu.
  const stopped = isOn && !pending && item.state === "disabled";
  if (stopped) {
    actions.push({ id: "turn-off", label: t("addons.switch_off"), run: () => void power.run(false) });
  }
  // Every installed add-on can be removed from here; one that is on is turned off as part of it.
  if (item.removable) {
    actions.push({ id: "remove", danger: true, label: t("addons.remove"), run: () => setConfirming(true) });
  }
  const statusText = pending
    ? t(isOn ? "addons.state.after_restart" : "addons.state.off_after_restart")
    : item.state === "enabled"
      ? t("addons.state.running")
      : item.reason
        ? t("addons.state.because", { reason: item.reason })
        : t("addons.state.off");
  const stateTone: StateTone = pending || stopped ? "warn" : item.state === "enabled" ? "ok" : "neutral";
  const stateWord = t(pending ? "addons.pill.restart" : stopped ? "addons.pill.stopped" : item.state === "enabled" ? "addons.pill.on" : "addons.pill.off");
  return (
    <Row id={`${base}-row`} aria-labelledby={`${base}-name`} title={name} titleId={`${base}-name`} state={needsYou(stateTone) ? stateTone : undefined} meta={
        <>
          <StateMark tone={stateTone}>{t("addons.pill.installed_state", { state: stateWord })}</StateMark>
          {item.version && ` · ${t("addons.version", { version: item.version })}`}
        </>
      } actions={<><OpenAddon name={item.name} label={name} page={props.page} onDetails={details.show} />{stopped ? (
            <Button disabled={again.busy || power.busy} loading={again.busy} aria-label={t("queue.addon_off.run_named", { name })} onClick={() => void again.run()}>
              {t("queue.addon_off.run")}
            </Button>
          ) : (
            <SwitchButton on={isOn} label={name} busy={power.busy} onRun={() => void power.run(!isOn)} />
          )}
          <RowMenu label={name} actions={actions} /></>}>
{item.description && <p className="pack-summary">{item.description}</p>}
{pending && (
            <p className="hint">
              {statusText}
              <RestartNowButton />
            </p>
          )}
{change.note && <RestartLine text={change.note} />}
{problem && (
            <p className="problem-note" role="alert">
              {problem}
            </p>
          )}
<details ref={details.ref} className="more-options" data-pack-details="">
<summary>{t("addons.details")}</summary>
{!pending && <p className="hint">{statusText}</p>}
{item.version && <p className="hint">{t("addons.version", { version: item.version })}</p>}
{isOn && item.signed_in != null && <p className="hint">{t(item.signed_in ? "addons.signed_in" : "addons.not_signed_in")}</p>}
<WhatLines what={item.what} base={base} />
</details>
{item.state === "enabled" && item.signed_in !== true && <AddonSecrets plugin={item.name} name={name} />}
{confirming && (
            <ConfirmAddonRemove
              name={name}
              on={item.enabled}
              busy={change.busy === "remove" || power.busy}
              onGo={() => {
                setConfirming(false);
                void (async () => {
                  // One that is on is turned off first (saying nothing of its own); if that is refused the row says why and nothing is removed.
                  if (item.enabled && !(await power.run(false, true))) return;
                  await change.remove();
                })();
              }}
              onCancel={() => setConfirming(false)}
            />
          )}
</Row>
  );
}
