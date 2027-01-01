// Sources: the places the assistant keeps reading, one row each with how often it reads and how the last read went.
// Mail set aside, changes a rule closed and mail read with nothing to do are on Handled for you.
// A source is added from a kind (the app's own or an add-on's) with a form built from that kind's settings; a row's menu
// reads it now, changes it, turns it off or on, and removes it, each with Undo. Sources are taken in without a restart.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
import { NO_RECORD_ACTS, useAct } from "../lib/act";
import { useConnection } from "../lib/connection";
import { isShortWait, waitWhen } from "../lib/olderRead";
import { day, whenText as when } from "../lib/dates";
import { failedText, problemText } from "../lib/problem";
import { ProblemDetails } from "./ProblemDetails";
import { startCursor } from "../lib/cursor";
import { placeOptions } from "./PlaceOptions";
import { failureText } from "../lib/sources";
import { everyChoices, everyText, readEveryText } from "../lib/read-every";
import { changedTime, reconcile, type Refreshed } from "../lib/refreshed";
import { serverFromAddress } from "../lib/mail-server";
import { formValues, labelOf, nest, prefill, valueAt, type Draft, type Item } from "../lib/settings";
import { useSettingWordsFromCache } from "../lib/setting-words";
import { freshSettings, inOrder, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { accountKey, signInNeed, signInOf } from "../lib/connections";
import { useReveal } from "../lib/reveal";
import { useSides } from "../lib/sides";
import { useToasts } from "../lib/toasts";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { LookBack } from "./LookBack";
import { RowMenu, type MenuAction } from "./RowMenu";
import { restoreFocus } from "./ModalPanel";
import { cursorInField, firstField } from "../lib/cursor";
import { MailServiceConnect, OTHER_MAILBOX } from "./MailServiceConnect";
import { MissingAddon, addonOfConnector } from "./MissingAddon";
import { RefreshedLines } from "./RefreshedLines";
import { ItemFields } from "./SettingRow";
import { SignIns, addonOfSignIn } from "./SignIns";
import { useSignInGuard, type RemovalResult } from "./ConfirmRemove";
import { ConnectionCardView } from "./ConnectionCard";
import { connectionCards, partKind, partNames, type ConnectionCard, type PartKind } from "../lib/connection-cards";
import { partStatus } from "../lib/connection-words";
import { Icon, type IconName } from "../ui/Icon";
import { HoldAction } from "./HoldAction";
import cardStyles from "./ConnectionCard.module.css";
import { listOf, SourceSides } from "./SourceSides";
import { Drawer } from "../ui/Drawer";
import { Skeleton, SkeletonRegion } from "../ui/Skeleton";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { RadioCard, RadioCards } from "../ui/RadioCard";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Actions } from "../ui/Actions";
import { FormBlock } from "../ui/FormBlock";
import { StateMark, needsYou } from "../ui/StateMark";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { GroupLabel } from "../ui/GroupLabel";
type Source = S["WatchSourceView"];
type Kind = S["WatchKindView"];
/** Opens the add form: from a sign-in, only the kinds of that sign-in's add-on; `n` tells one request from the next. */
export interface AddRequest {
  plugin: string | null;
  n: number;
  /** From Today's "Connect a mailbox": with services to sign in to, the list of them is shown (their one button is the way
   * in) and the form opens only when there is none. */
  services?: boolean;
}

type T = (key: string, vars?: Record<string, string | number>) => string;

/** How the last read went, in words. A failed read says it failed here; its reason is shown beside it. */
export function lastReadText(source: Source, t: T, tn?: (key: string, n: number, vars?: Record<string, string | number>) => string): string {
  const last = source.last;
  if (!last) return t("sources.never");
  // Data older than the source's normal refresh is never worded as "nothing new".
  if (last.outcome === "ok" && source.old_data_days && tn) return tn("sources.last.old_data", source.old_data_days);
  if (last.outcome === "ok" && last.older_copy) return t("sources.last.older_copy");
  switch (last.outcome) {
    case "ok":
      // Only what there is: "2 new, 1 removed", never "0 changed".
      // A folder with no new file for a while says only that: whether it is still syncing can't be seen from here, so it is never
      // "Nothing new".
      return last.new + last.changed + last.removed === 0
        ? source.quiet_since
          ? t("sources.last.quiet", { date: day(source.quiet_since) })
          : t("sources.last.nothing")
        : [
            last.new > 0 ? t("sources.last.new", { n: last.new }) : "",
            last.changed > 0 ? t("sources.last.changed", { n: last.changed }) : "",
            last.removed > 0 ? t("sources.last.gone", { n: last.removed }) : "",
          ]
            .filter(Boolean)
            .join(", ");
    case "baseline":
      return t("sources.last.baseline");
    case "offline":
      return t("sources.last.offline");
    case "throttled":
      // Why it waits and until when: the service asked to wait, and the read is tried again by itself.
      if (last.retry_at && isShortWait(last.retry_at)) return t("sources.last.throttled_soon", { when: waitWhen(last.retry_at, t) });
      return last.retry_at && when(last.retry_at) ? t("sources.last.throttled_until", { when: when(last.retry_at) }) : t("sources.last.throttled");
    default:
      return t("sources.last.failed");
  }
}

/** How private what a source holds is, and why: the person's own choice, the sides it serves, or the usual. */
export function privacyFact(source: Source, t: T): string {
  const level = t(`sources.level.${source.data_level ?? "internal"}`);
  const sides = source.data_level_sides ?? [];
  if (source.data_level_from === "source") return t("sources.privacy.own", { level });
  if (source.data_level_from === "side" && sides.length > 0) return t("sources.privacy.side", { level, sides: sides.join(", ") });
  return t("sources.privacy.plain", { level });
}

/** Why a source can't be read, while its last read failed. */
export function problemOf(source: Source, t: T, has: (key: string) => boolean): string | null {
  if (source.last?.outcome !== "failed") return null;
  return failureText(source, t, has) || t("sources.problem_generic");
}

type Form = { type: "add"; plugin: string | null; account?: string } | { type: "change"; id: string };

/** The name the new source was given: the one the person typed, else the one the app made from what it reads (the first
 * source the save added). */
function addedLabel(saved: S["SettingsSaved"], typed: string, fallback: string): string {
  const change = saved.changes.find((c) => c.key === "watch.sources");
  const before = new Set(((change?.before as Array<{ id?: string }> | undefined) ?? []).map((x) => x.id));
  const added = ((change?.after as Array<{ id?: string; label?: string }> | undefined) ?? []).find((x) => !before.has(x.id));
  return typed.trim() || added?.label || fallback;
}

/** Saving a change to the list of sources: the fresh fingerprint, the save, then the read-back with Undo. A refusal is
 * said in a toast. */
export function useSourceSave() {
  const { t } = useWords();
  const { push } = useToasts();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  return useCallback(
    async (
      run: (fingerprint: string) => Promise<S["SettingsSaved"]>,
      message: string,
      onRefused?: () => void,
    ): Promise<boolean> => {
      try {
        // One at a time, each on the fingerprint the one before answered with.
        await inOrder(async () => {
          const saved = await run(await fingerprint());
          await afterSave(saved, { message });
        });
        return true;
      } catch (err) {
        if (onRefused && err instanceof ApiError && err.status === 428) {
          onRefused();
          return false;
        }
        push({ message: failedText(err, t), tone: "warn" });
        return false;
      }
    },
    [fingerprint, afterSave, push, t],
  );
}

/** Removing a connection: at once with Undo, or, when removing it deletes its saved sign-in at once, after a
 * question that says what will be lost (the cursor on Cancel). */
type Removable = { id: string; label: string; removal_deletes_sign_in?: boolean | null };

export function useRemoveSource(): { remove: (source: Removable) => void; dialog: ReactNode } {
  const { t } = useWords();
  const save = useSourceSave();
  const guard = useSignInGuard();
  const client = useQueryClient();
  // Delete everything is offered where the app runs on the person's own computer.
  const local = useQuery({ queryKey: ["setup"], queryFn: api.setup }).data?.local ?? false;
  const remove = (source: Removable) => {
    // A mailbox goes with its parts (its sent mail), so the words name them all.
    const parts = (client.getQueryData<Source[]>(["watch"]) ?? []).filter((s) => s.mailbox === source.id).map((s) => s.label);
    const goes = parts.length > 0 ? `_with_parts` : "";
    const names = { label: source.label, parts: listOf(parts) };
    guard.remove(
      (yes) =>
        new Promise<RemovalResult>((done) => {
          void save(
            (fingerprint) => api.removeSource(source.id, fingerprint, yes),
            t(`sources.removed_toast${goes}`, names),
            () => done("refused"),
          ).then(done);
        }),
      {
        title: t("sources.remove_title", { label: source.label }),
        text: t(`sources.remove_text${goes}`, names) + (local ? ` ${t("sources.remove_text_delete")}` : ""),
        go: t("sources.remove_go"),
      },
      !!source.removal_deletes_sign_in,
    );
  };
  return { remove, dialog: guard.dialog };
}

/** What a page of connections is while it loads: account cards at the cards' height, and the block of accounts under them,
 * so nothing jumps when the answer comes. */
function ConnectionsSkeleton() {
  return (
    <SkeletonRegion shape="connections" className={cardStyles.skeleton}>
      {[0, 1].map((n) => (
        <div key={n} className={cardStyles.skeletonCard} aria-hidden="true">
          <span className={cardStyles.skeletonHead}>
            <span className={cardStyles.skeletonIcon} />
            <span className={cardStyles.skeletonLines}>
              <span className={cardStyles.skeletonBar} />
              <span className={`${cardStyles.skeletonBar} ${cardStyles.skeletonShort}`} />
            </span>
          </span>
          {[0, 1].map((m) => (
            <span key={m} className={cardStyles.skeletonPart}>
              <span className={cardStyles.skeletonLines}>
                <span className={cardStyles.skeletonBar} />
                <span className={`${cardStyles.skeletonBar} ${cardStyles.skeletonShort}`} />
              </span>
            </span>
          ))}
        </div>
      ))}
      <div className={`${cardStyles.skeletonCard} ${cardStyles.skeletonAccounts}`} aria-hidden="true" />
    </SkeletonRegion>
  );
}

export function Sources(props: {
  onAsk: (question?: string) => void;
  add?: AddRequest | null;
  /** The request to add one has been taken up, so it isn't repeated the next time the screen opens. */
  onAddOpened?: () => void;
  /** Opens Add-ons, from the accounts section when no add-on signs in to a service yet. */
  onOpenAddons?: () => void;
  /** Opens Quick links, which the line under the introduction points to. */
  onOpenLinks?: () => void;
}) {
  const { t } = useWords();
  const offline = useConnection().offline;
  const addTitleId = useId();
  // A source that has never been read is checked on again soon: it is read within a minute of being added.
  // Whether there is no AI account yet, once that has been read (an unread answer never says there is none).
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  const noAi = accounts.isSuccess && accounts.data.length === 0;
  const sources = useQuery({
    queryKey: ["watch"],
    queryFn: api.watchSources,
    refetchInterval: (query) => (query.state.data?.some((s) => s.enabled && !s.last) ? 15_000 : false),
  });
  const sourcesFailure = useLoadFailure(sources);
  const kinds = useQuery({ queryKey: ["watch-kinds"], queryFn: api.watchKinds });
  const signIns = useQuery({ queryKey: ["sign-ins"], queryFn: api.signIns });
  const cards = connectionCards(sources.data ?? [], signIns.data ?? [], (name, n) => t("sources.name.numbered", { name, n }));
  // A restart is one act for every account, so Connections says it once above the cards, and each card leaves it out.
  const restartWaits = (sources.data ?? []).some((s) => s.reading?.phase === "held" && s.reading.why === "restart");
  // The status panel sends the person to one account's choice of how far back to read: that card opens on it.
  const [older, setOlder] = useState<{ key: string; n: number } | null>(null);
  useReveal("older_mail", (key) => {
    const holds = cards.some((card) => card.kind === "account" && card.sources.some((s) => accountKey(s) === key));
    if (holds) setOlder((was) => ({ key, n: (was?.n ?? 0) + 1 }));
    return holds;
  });
  // "Read older mail" sends the person to one source's look further back: its row opens on it.
  const [lookBack, setLookBack] = useState<{ id: string; n: number } | null>(null);
  useReveal("look_back", (id) => {
    const holds = (sources.data ?? []).some((s) => s.id === id && (s.look_back_choices ?? []).length > 0);
    if (holds) setLookBack((was) => ({ id, n: (was?.n ?? 0) + 1 }));
    return holds;
  });
  const [form, setForm] = useState<Form | null>(() => (props.add && !props.add.services ? { type: "add", plugin: props.add.plugin } : null));
  const [addDirty, setAddDirty] = useState(false);
  const [seen, setSeen] = useState(props.add?.n ?? 0);
  // A request that asks for the services first waits for the list of them: with some, the list is brought into view; with
  // none, the form opens.
  const [servicesFirst, setServicesFirst] = useState(props.add?.services === true);
  // Another request to add one (from Today or a sign-in) opens the form again, on its kinds.
  if (props.add && props.add.n !== seen) {
    setSeen(props.add.n);
    setServicesFirst(props.add.services === true);
    if (!props.add.services) {
      setAddDirty(false);
      setForm({ type: "add", plugin: props.add.plugin });
    }
  }
  useEffect(() => {
    if (!servicesFirst || signIns.isPending) return;
    setServicesFirst(false);
    if (signIns.data && signIns.data.length > 0) {
      const title = document.getElementById("sign-ins-title");
      title?.scrollIntoView?.({ block: "start" });
      title?.setAttribute("tabindex", "-1");
      title?.focus({ preventScroll: true });
    } else {
      setForm({ type: "add", plugin: null });
    }
  }, [servicesFirst, signIns.isPending, signIns.data]);
  const { add, onAddOpened } = props;
  useEffect(() => {
    if (add) onAddOpened?.();
  }, [add, onAddOpened]);
  // Only a failure already there when the screen opened is announced at once; later refreshes don't repeat it.
  const [announce, setAnnounce] = useState<Set<string> | null>(null);
  if (sources.data && announce === null) {
    setAnnounce(new Set(sources.data.filter((s) => s.failures >= 1).map((s) => s.id)));
  }
  const addButton = "source-add-button";
  // Pressing the button always opens the form, scrolled into view with the cursor in its first field: one already open is
  // kept as it is, with what was typed in it, and gets the cursor.
  const openAdd = () => {
    const open = form?.type === "add" ? document.querySelector<HTMLElement>("form[data-add-connection]") : null;
    if (!open) {
      setAddDirty(false);
      setForm({ type: "add", plugin: null });
      return;
    }
    open.scrollIntoView?.({ block: "nearest" });
    (firstField(open) ?? open.querySelector<HTMLElement>("h3"))?.focus({ preventScroll: true });
  };
  const closeAdd = () => {
    setAddDirty(false);
    setForm(null);
    restoreFocus(() => document.getElementById(addButton));
  };
  return (
    <section className="panel-section" aria-labelledby="sources-title">
      <div className="heading">
        <h2 id="sources-title" tabIndex={-1} data-section-heading="">
          {t("sources.title")}
        </h2>
        <Actions>
          <Button
            id={addButton}
            icon="plus"
            disabled={offline}
            aria-expanded={form?.type === "add"}
            onClick={openAdd}
          >
            {t("sources.add")}
          </Button>
        </Actions>
      </div>
      <p className="hint">{t("sources.intro")}</p>
      <p className="hint">
        {t("sources.links_pointer")}{" "}
        <a
          href={viewHref(settingsView("links"))}
          onClick={(e) => {
            // A plain click moves within the app; a modified one (a new tab) keeps its link.
            if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !props.onOpenLinks) return;
            e.preventDefault();
            props.onOpenLinks();
          }}
        >
          {t("sources.links_open")}
        </a>
      </p>
      <Drawer
        open={form?.type === "add"}
        title={form?.type === "add" && form.account ? t("sources.add_title_for", { account: form.account }) : t("sources.add_title")}
        titleId={addTitleId}
        dirty={addDirty}
        wide
        onClose={closeAdd}
      >
        {form?.type === "add" && (
          <SourceForm
            key={`add-${seen}-${form.plugin ?? ""}`}
            mode={{ type: "add", plugin: form.plugin, account: form.account }}
            kinds={kinds.data}
            kindsFailed={kinds.isError}
            twoStep
            titleId={addTitleId}
            onDirty={setAddDirty}
            onClose={closeAdd}
          />
        )}
      </Drawer>
      {!sourcesFailure.failed && sources.isPending ? (
        <ConnectionsSkeleton />
      ) : sourcesFailure.failed ? (
        <LoadFailed
          message={t("sources.load_failed")}
          onRetry={() => {
            void sources.refetch();
            void signIns.refetch();
          }}
        />
      ) : cards.length === 0 ? (
        // Asking how to add one needs an AI account; with none, the way on is choosing one, not a question that can't be answered.
        noAi ? (
          <EmptyState text={t("sources.empty_no_ai")} action={{ label: t("sources.empty_choose_ai"), href: viewHref("settings/ai") }} />
        ) : (
          <EmptyState title={t("sources.empty_title")} text={t("sources.empty")}>
            <Button variant="primary" aria-expanded={form?.type === "add"} onClick={openAdd}>
              {t("sources.empty_add")}
            </Button>
            <Button variant="quiet" onClick={() => props.onAsk(t("sources.ask_text"))}>
              {t("sources.empty_ask")}
            </Button>
          </EmptyState>
        )
      ) : (
        <>
        {restartWaits && (
          <div className="hint-row" data-restart-once="">
            <p className="hint" role="status">
              {t("sources.restart_once")}
            </p>
            <HoldAction why="restart" />
          </div>
        )}
        <ul className={cardStyles.cards} aria-label={t("sources.title")} data-connection-cards="">
          {cards.map((card) => (
            <li key={card.key}>
              <ConnectionCardView
                card={card}
                privacy={privacyOnce(card)}
                older={older && card.sources.some((s) => accountKey(s) === older.key) ? older.n : 0}
                shows={lookBack && card.sources.some((s) => s.id === lookBack.id) ? lookBack.n : 0}
                openAtFirst={cards.filter((c) => c.kind === "account").length <= 1 ? true : false}
                onChooseSource={(plugin, _kind, account) => {
                  setAddDirty(false);
                  setForm({ type: "add", plugin, account });
                }}
                renderPart={(source, showPrivacy, hideStatus) => (
                  <SourcePart
                    key={source.id}
                    hideStatus={hideStatus}
                    source={source}
                    inAccount={card.kind === "account"}
                    name={partNames(card.sources, (kind) => t(`connection.part.${kind}`)).get(source.id)}
                    showPrivacy={showPrivacy}
                    alert={announce?.has(source.id) ?? false}
                    lookBack={lookBack?.id === source.id ? lookBack.n : 0}
                    kinds={kinds.data}
                    kindsFailed={kinds.isError}
                    signedOutOf={signedOutOf(source, signIns.data)}
                    onOpenAddons={props.onOpenAddons}
                    changing={form?.type === "change" && form.id === source.id}
                    onChange={() => setForm({ type: "change", id: source.id })}
                    onChanged={() => setForm(null)}
                  />
                )}
              />
            </li>
          ))}
        </ul>
        </>
      )}
      {!sources.isPending && !sourcesFailure.failed && <SignIns
        accountsIn="cards"
        folded={cards.some((c) => c.kind === "account")}
        onOpenAddons={() => props.onOpenAddons?.()}
        onChooseSource={(plugin, _kind, account) => {
          setAddDirty(false);
          setForm({ type: "add", plugin, account });
        }}
      />}
    </section>
  );
}

/** The privacy of an account's connections said once in its header, when they all share one level; none when they differ. */
function privacyOnce(card: ConnectionCard): ReactNode | null {
  if (card.kind !== "account" || card.sources.length === 0) return null;
  const levels = new Set(card.sources.map((s) => s.data_level ?? "internal"));
  if (levels.size !== 1) return null;
  return <PrivacyText source={card.sources[0]} />;
}

/** A connection's privacy as plain words in its meta line, never a bordered tag; a screen reader hears the longer sentence. */
function PrivacyText(props: { source: Source }) {
  const { t } = useWords();
  return (
    <span className={cardStyles.privacyText} data-privacy="">
      {privacyFact(props.source, t)}
    </span>
  );
}

/** The label of the sign-in a source reads through when nobody is signed in to it, else none. */
export function signedOutOf(source: Pick<Source, "connector" | "account" | "sign_in">, signIns: S["SignInView"][] | undefined): string | null {
  const mine = signInOf(source, signIns);
  // A source whose sign-in isn't named could read through any of its add-on's: signed out only when all of them are.
  const could = source.sign_in ? [mine] : (signIns ?? []).filter((s) => addonOfSignIn(s.name) === addonOfConnector(source.connector));
  return mine && could.every((s) => s?.status !== "signed_in") ? mine.label : null;
}

const PART_ICON: Record<PartKind, IconName> = { inbox: "inbox", sent: "send", deleted: "archive", calendar: "calendar" };

/** One connection as a row of its card: what it is, what it holds, how it stands, its menu, and under it whatever needs
 * saying about it (why it can't be read, the form that changes it). */
function SourcePart(props: {
  source: Source;
  /** In an account's card: named by what it is (Inbox, Sent mail, Deleted mail, Calendar). Otherwise by its own label. */
  inAccount: boolean;
  /** Its name in the account's card, which no other row of the card has. */
  name?: string;
  showPrivacy: boolean;
  alert: boolean;
  /** Grows each time the person is sent here to read older mail: the look further back opens with the cursor on its list. */
  lookBack: number;
  /** The account says once that nothing has been read yet, so the row does not say it again. */
  hideStatus?: boolean;
  kinds: Kind[] | undefined;
  kindsFailed: boolean;
  /** The service the person has signed out of that this source reads from, so it is not read until they sign in again. */
  signedOutOf?: string | null;
  changing: boolean;
  onChange: () => void;
  onChanged: () => void;
  onOpenAddons?: () => void;
}) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const save = useSourceSave();
  // Every action of a connection needs the network: held while the app is offline, and the offline bar says why.
  const offline = useConnection().offline;
  const [busy, setBusy] = useState(false);
  const [looking, setLooking] = useState(props.lookBack > 0);
  const [askedBack, setAskedBack] = useState(props.lookBack);
  if (props.lookBack !== askedBack) {
    setAskedBack(props.lookBack);
    setLooking(true);
  }
  const { source } = props;
  const titleId = `source-${source.id}`;
  const menuId = `${titleId}-menu`;
  // An account that has to sign in is told once for the account, in its card, and not as a problem under each of its rows. A source
  // with no account (a mailbox read with a password) that the service refused has no card, so its row says why.
  // The account's card tells a sign-in that has to be asked for again once, with the reason and its details; a signed-in account's rows don't repeat it.
  const accountTold = source.account_state === "signed_out" || source.account_state === "expired" || (!!source.account && signInNeed(source) === "again");
  const problem = signInNeed(source) && accountTold ? null : problemOf(source, t, has);
  const lastWhen = source.read_at ? when(source.read_at) : "";
  const lastWords = lastReadText(source, t, tn);
  // Told from this connection's own state and its account's: a row that is not being read (its account is signed out, or
  // has to sign in again) never says Read, whatever its last read said.
  const status = partStatus(source, t, tn);
  const kind = props.inAccount ? partKind(source) : null;

  // Set when the press found another read of this source under way: when the last run was then, so the list showing a later run
  // (a read that failed is one too) says what that read found.
  const [waitingOn, setWaitingOn] = useState<{ ranAt: string | null } | null>(null);
  const { push } = useToasts();
  const readNow = async () => {
    setBusy(true);
    await act(
      async () => {
        const fresh = await api.readSource(source.id);
        // A read under way answered nothing new, so the list is left as it is.
        if (fresh.reading_now) return fresh;
        // Show what the read found at once, without waiting for the list to be fetched again.
        client.setQueryData<Source[]>(["watch"], (all) => all?.map((s) => (s.id === fresh.id ? fresh : s)));
        return fresh;
      },
      (fresh) =>
        fresh.reading_now
          ? { message: t("sources.read_under_way", { label: fresh.label }) }
          : { message: t("sources.read_toast", { label: fresh.label, result: problemOf(fresh, t, has) ?? lastReadText(fresh, t, tn) }) },
      undefined,
      NO_RECORD_ACTS.readSource,
    ).then((fresh) => {
      if (fresh?.reading_now) setWaitingOn({ ranAt: fresh.last?.started_at ?? null });
    });
    setBusy(false);
  };
  // The read that was under way ended: the list shows a later read than the one the press found, and the result is said.
  useEffect(() => {
    if (!waitingOn || (source.last?.started_at ?? null) === waitingOn.ranAt) return;
    setWaitingOn(null);
    push({ message: t("sources.read_toast", { label: source.label, result: problemOf(source, t, has) ?? lastReadText(source, t, tn) }) });
  }, [waitingOn, source, push, t, tn, has]);
  // After a first read that only noted what was there: hand the assistant the recent past and near future now.
  const recent = () =>
    void act(
      () => api.handInRecent(source.id),
      () => ({ message: t("sources.recent_toast", { label: source.label }) }),
    );
  const turn = (enabled: boolean) =>
    void save(
      (fingerprint) => api.changeSource(source.id, { enabled, fingerprint }),
      t(enabled ? "sources.turned_on_toast" : "sources.turned_off_toast", { label: source.label }),
    );
  const removal = useRemoveSource();
  const remove = () => removal.remove(source);

  const actions: MenuAction[] = [
    { id: "read", label: t("sources.read_now"), run: () => void readNow(), disabled: !source.enabled || busy || offline },
    { id: "recent", label: t("sources.recent"), run: recent, disabled: busy || source.items === 0 || offline },
    { id: "change", label: t("sources.change"), run: props.onChange, disabled: offline },
    // Offered only when the source can be asked for older mail (it says so by listing the days to pick from).
    ...(source.looked_back_to && (source.look_back_choices ?? []).length > 0
      ? [{ id: "look_back", label: t("coverage.look_back.open"), run: () => setLooking(true), disabled: offline }]
      : []),
    { id: "power", label: t(source.enabled ? "sources.turn_off" : "sources.turn_on"), run: () => turn(!source.enabled), disabled: offline },
    { id: "remove", danger: true, label: t("sources.remove"), run: remove, disabled: offline },
  ];

  // Until a read has worked there is no count to give: "0 items" would say it was read and found nothing.
  const items = source.read_at && source.items > 0 ? tn("sources.items", source.items) : "";
  const unmatched = source.holds === "absence" ? (source.unmatched_names ?? []) : [];
  const facts = [
    source.connector_label || t("sources.kind_none"),
    ...(source.holds === "absence" ? [t("sources.holds.absence")] : []),
    items,
    ...(source.author_name ? [t("sources.written_by", { name: source.author_name })] : []),
    ...(source.account ? [t("sources.reads_account", { account: source.account })] : []),
  ].filter(Boolean);
  const stopped = !source.enabled ? null : (props.signedOutOf ?? (signInNeed(source) === "signed_out" ? (source.account ?? source.connector_label) : null)) || null;
  const every = stopped ? t("sources.not_read_signed_out", { label: stopped }) : source.enabled ? readEveryText(source.every_minutes, tn) : "";
  const schedule = [every, source.read_at ? t("sources.last_read", { when: lastWhen }) : ""];
  const changed = source.last?.outcome === "ok" && source.last.new + source.last.changed + source.last.removed > 0;
  const found = [
    source.last && (!kind || changed || source.last.outcome === "throttled") ? lastWords : "",
    source.failures > 1 ? t("sources.failures", { n: source.failures }) : "",
  ].filter(Boolean);
  const lines = kind
    ? [[kind === "calendar" && source.holds === "absence" ? t("sources.holds.absence") : t(`connection.part.${kind}_what`), items, every].filter(Boolean).join(" · "), found.join(" · ")]
    : [facts.join(" · "), schedule.filter(Boolean).join(" · "), found.join(" · ")];
  const extra = Boolean(
    source.last?.unsorted ||
      (!source.connector_label && addonOfConnector(source.connector)) ||
      problem ||
      unmatched.length > 0 ||
      (source.connector === "mailbox" && source.enabled) ||
      looking ||
      props.changing,
  );
  return (
    <li className={cardStyles.part} aria-label={source.label} data-source-row={source.id} data-state={needsYou(status.tone) ? status.tone : undefined}>
      <span className={cardStyles.lead} aria-hidden="true">
        <Icon name={kind ? PART_ICON[kind] : source.reads?.includes("mail") ? "inbox" : "folder"} />
      </span>
      <div className={cardStyles.main}>
        <p className={cardStyles.titleLine}>
          <span className={cardStyles.title} id={titleId} data-part-name="">
            {kind ? (props.name ?? t(`connection.part.${kind}`)) : source.label}
          </span>
          {props.showPrivacy && <PrivacyText source={source} />}
        </p>
        {lines.filter(Boolean).map((line, i) => (
          <p key={i} className={cardStyles.meta}>
            {line}
          </p>
        ))}
      </div>
      <div className={cardStyles.status}>
        {!props.hideStatus && (
          <StateMark tone={status.tone} quiet>
            {status.text}
          </StateMark>
        )}
      </div>
      <div className={cardStyles.menu}>
        <RowMenu label={source.label} title={kind ? (props.name ?? t(`connection.part.${kind}`)) : undefined} actions={actions} buttonId={menuId} />
        {removal.dialog}
      </div>
      {extra && (
        <div className={cardStyles.extra} data-source-row-details="">
          {source.last?.unsorted && (
            <p className="hint" data-unsorted="">
              <strong>{t("sources.unsorted")}</strong> {source.last.unsorted}
            </p>
          )}
          {!source.connector_label && addonOfConnector(source.connector) && (
            <MissingAddon plugin={addonOfConnector(source.connector)!} onOpenAddons={props.onOpenAddons} />
          )}
          {problem && (
            <p className="problem-note" role={props.alert ? "alert" : undefined}>
              {problem}{" "}
              <ProblemDetails source={source} />
            </p>
          )}
          {unmatched.length > 0 && <UnmatchedNames source={source} names={unmatched} />}
          {source.connector === "mailbox" && source.enabled && !problem && <SentFolderOffer source={source} save={save} />}
          {looking && <LookBack key={props.lookBack} source={source} onClose={() => { setLooking(false); restoreFocus(() => document.getElementById(menuId)); }} />}
          {props.changing && (
            <SourceForm
              mode={{ type: "change", source }}
              kinds={props.kinds}
              kindsFailed={props.kindsFailed}
              onClose={() => {
                props.onChanged();
                restoreFocus(() => document.getElementById(menuId));
              }}
            />
          )}
        </div>
      )}
    </li>
  );
}

/** Under a calendar that holds who is away: the names in it that no known person has, counted, each with "Add as a person".
 * Adding one makes the person and reads the calendar again, so their days are written at once. */
function UnmatchedNames(props: { source: Source; names: string[] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const add = (name: string) =>
    void act(
      async () => {
        await api.addPerson({ full_name: name, aliases: [] });
        const fresh = await api.readSource(props.source.id);
        client.setQueryData<Source[]>(["watch"], (all) => all?.map((s) => (s.id === fresh.id ? fresh : s)));
        void client.invalidateQueries({ queryKey: ["people"] });
        return fresh;
      },
      () => ({ message: t("sources.unmatched.added_toast", { name }) }),
    );
  return (
    <div data-unmatched="">
      <p className="hint">{tn("sources.unmatched", props.names.length)}</p>
      <ul className="plain-list">
        {props.names.map((name) => (
          <li key={name}>
            <span>{name}</span>{" "}
            <Button variant="quiet" size="sm" aria-label={t("sources.unmatched.add_named", { name })} onClick={() => add(name)}>
              {t("sources.unmatched.add")}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One line under a mailbox: the folder of mail the person sent, as a second source, so promises they make are noticed. The
 * list is the mailbox's own, with the folder its server marks as sent picked already (the person picks when it marks none);
 * a folder already read isn't offered. It is taken in quietly like any new source. */
function SentFolderOffer(props: { source: Source; save: ReturnType<typeof useSourceSave> }) {
  const { t } = useWords();
  const id = useId();
  const found = useQuery({ queryKey: ["watch-folders", props.source.id], queryFn: () => api.watchFolders(props.source.id), retry: false, staleTime: 300_000 });
  const [picked, setPicked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const data = found.data;
  if (!data) return null;
  const taken = data.taken ?? [];
  const options = data.folders.filter((f) => !taken.includes(f));
  if (options.length === 0 || (data.sent && taken.includes(data.sent))) return null;
  const marked = data.sent && options.includes(data.sent) ? data.sent : "";
  const folder = picked ?? marked;
  const add = async () => {
    setBusy(true);
    await props.save((fingerprint) => api.addSentFolder(props.source.id, { folder, label: t("sources.sent.label", { label: props.source.label }), fingerprint }), t("sources.sent.added_toast", { label: props.source.label }));
    setBusy(false);
  };
  return (
    <div className="sent-offer" data-sent-offer="">
      <label className="hint" htmlFor={id}>
        {t("sources.sent.offer")}
      </label>
      <Select id={id} aria-label={t("sources.sent.folder")} value={folder} onChange={(e) => setPicked(e.target.value)}>
        {!marked && <option value="">{t("sources.sent.choose")}</option>}
        {options.map((f) => (
          <option key={f} value={f}>
            {f}
          </option>
        ))}
      </Select>
      <Button size="sm" disabled={!folder || busy} onClick={() => void add()}>
        {t("sources.sent.add")}
      </Button>
    </div>
  );
}

/** The names a calendar's color is picked from (the colors themselves are the theme's). */
const CALENDAR_COLORS = ["blue", "teal", "green", "orange", "red", "pink", "purple", "gray"] as const;

/** The mailbox settings that name a folder of the mailbox. */
const FOLDER_SETTINGS = ["sent_folder", "archive_folder"];

/** The form that adds a connection, for a screen that isn't Connections (setup's own frame). Kinds are read here. */
export function AddConnection(props: { plugin: string | null; kind?: string; onClose: () => void; onDirty?: (dirty: boolean) => void }) {
  const kinds = useQuery({ queryKey: ["watch-kinds"], queryFn: api.watchKinds });
  return <SourceForm mode={{ type: "add", plugin: props.plugin, kind: props.kind }} kinds={kinds.data} kindsFailed={kinds.isError} onClose={props.onClose} onDirty={props.onDirty} />;
}

/** `kind` is a kind already chosen (the mailbox of "Another mailbox"): its fields show at once, with no list of kinds. */
type Mode = { type: "add"; plugin: string | null; kind?: string; account?: string } | { type: "change"; source: Source };

/** The form for adding a source or changing one: the kind (adding only), a name, how often, a project (adding only)
 * and the settings that kind takes, as the Settings screen shows them. */
function SourceForm(props: {
  mode: Mode;
  kinds: Kind[] | undefined;
  kindsFailed: boolean;
  onClose: () => void;
  twoStep?: boolean;
  onDirty?: (dirty: boolean) => void;
  /** Inside a drawer, the id of the drawer's title: the form is named by it and does not repeat it. */
  titleId?: string;
}) {
  const { t, tn, has } = useWords();
  const afterSave = useAfterSave();
  const fresh = useFreshFingerprint();
  const client = useQueryClient();
  // What a setting changed to is said as the setting says it everywhere, not as the file holds it.
  const settingWords = useSettingWordsFromCache();
  const base = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const { mode } = props;
  const adding = mode.type === "add";
  const source = mode.type === "change" ? mode.source : null;
  const given = mode.type === "add" ? mode.kind : undefined;
  const [step, setStep] = useState<"kind" | "details">(props.twoStep && adding && !given ? "kind" : "details");
  const choosingKind = props.twoStep && adding && !given && step === "kind";
  const showingDetails = !props.twoStep || !adding || !!given || step === "details";
  // With nothing beside Personal the places a connection can be filed are areas of the person's life.
  const { justMe, personal: personalSide, sides: sideList } = useSides();

  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: !adding });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects, enabled: adding });
  const authors = useQuery({ queryKey: ["watch-authors"], queryFn: api.watchAuthors });
  // Whether the app can keep a typed secret: a hosted app takes only where it is kept.
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  // With no AI account, once that has been read, what is added waits for one: the toast after adding says so.
  const aiAccounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  const noAiYet = aiAccounts.isSuccess && aiAccounts.data.length === 0;

  const available = (props.kinds ?? []).filter((k) => mode.type !== "add" || !mode.plugin || k.plugin === mode.plugin);
  const [picked, setPicked] = useState<string | null>(null);
  const chosen = source ? source.connector : (given ?? picked ?? (available.length === 1 ? available[0].name : ""));
  const kind = (props.kinds ?? []).find((k) => k.name === chosen);
  // A mailbox connected through one of the mail services by name takes its own two fields, so the full form steps aside.
  const [guide, setGuide] = useState("");
  const [guideHolds, setGuideHolds] = useState(false);
  const guided = adding && chosen === "mailbox" && guide !== "" && guide !== OTHER_MAILBOX;
  // With mail services on offer, a mailbox added from the list of kinds starts at that list and shows its own fields only
  // once "Another mailbox" is chosen; a mailbox already chosen as "Another mailbox" shows its fields at once.
  const mailServices = useQuery({ queryKey: ["mail-services"], queryFn: api.mailServices, enabled: adding && chosen === "mailbox" && !given });
  const listFirst = adding && chosen === "mailbox" && !given && (mailServices.data?.length ?? 0) > 0 && guide === "";

  const [label, setLabel] = useState(source?.label ?? "");
  const [every, setEvery] = useState(source?.every_minutes_set ? String(source.every_minutes) : "");
  const [project, setProject] = useState("");
  const [author, setAuthor] = useState(source?.author ?? "");
  const [account, setAccount] = useState(source?.account ?? (mode.type === "add" ? (mode.account ?? "") : ""));
  const [color, setColor] = useState<string>(source?.color ?? "");
  // Whose work is on it: asked when a page or feed is added (another group's is chosen) and kept on the source after.
  // What a calendar's entries are: meetings, or who is away.
  const [holds, setHolds] = useState<"meetings" | "absence">(source?.holds ?? "meetings");
  const [stanceChoice, setStanceChoice] = useState<"follow" | "understand" | "">(source?.stance ?? "");
  // A mail source can hold the person's own capture: a folder or label of it, or mail to an address of theirs.
  const [capture, setCapture] = useState<boolean>(source?.capture ?? false);
  const [captureAddress, setCaptureAddress] = useState<string>(source?.capture_address ?? "");
  // The mailbox this connection is a part of (its sent mail), when it is one.
  const mailbox = source?.mailbox ? client.getQueryData<Source[]>(["watch"])?.find((s) => s.id === source.mailbox) : undefined;
  // The privacy the person set for this connection ("" follows its sides, else the usual).
  const [level, setLevel] = useState<string>(source?.data_level_own ?? "");
  const [edits, setEdits] = useState<Record<string, Draft>>({});
  const [pasted, setPasted] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  // What a refused add or change said about one setting, shown on that setting's own row until it is changed.
  const [fieldProblems, setFieldProblems] = useState<Record<string, string>>({});
  // The settings as they were when the form opened: what the typed values were made from. A save sends this one, so a
  // change made meanwhile is refused rather than overwritten; it moves on only after the person was told.
  const [opened, setOpened] = useState<string | null>(null);
  // What the form showed when it opened (or was last refreshed), to tell which fields the person touched after a refusal,
  // and what a refusal refreshed.
  const shown = useRef({ label: source?.label ?? "", every: source?.every_minutes_set ? String(source.every_minutes) : "", author: source?.author ?? "", account: source?.account ?? "", color: source?.color ?? "" });
  const storedWas = useRef<unknown>(undefined);
  const [refreshed, setRefreshed] = useState<{ lines: Refreshed[]; time: string }>({ lines: [], time: "" });

  // The cursor starts in the form's first field (the kind to add, else the name), or on its heading until one has loaded.
  const formEl = useRef<HTMLFormElement>(null);
  const [refocus, setRefocus] = useState<{ field: string | null } | null>(null);
  useEffect(() => {
    if (!refocus || busy) return;
    const root = formEl.current;
    if (!root || cursorInField(root)) return;
    const { field } = refocus;
    const named = field ? root.querySelector<HTMLElement>(`input[id$="-setting-${CSS.escape(field)}"], select[id$="-setting-${CSS.escape(field)}"], textarea[id$="-setting-${CSS.escape(field)}"], input[id$="-setting-${CSS.escape(field)}-typed"]`) : null;
    (named ?? firstField(root))?.focus({ preventScroll: true });
    setRefocus(null);
  }, [refocus, busy]);
  useEffect(() => {
    heading.current?.scrollIntoView?.({ block: "nearest" });
    return formEl.current ? startCursor(formEl.current, props.titleId ?? `${base}-title`) : undefined;
    // Once, when the form opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Moving between the two steps puts the cursor in the new step's first field, never leaves it on the page behind. A
  // person who is in a field of the new step already keeps the cursor there, so what they type next lands where they are.
  const stepSeen = useRef(step);
  useEffect(() => {
    if (stepSeen.current === step) return;
    stepSeen.current = step;
    const frame = window.requestAnimationFrame(() => {
      const root = formEl.current;
      if (!root || cursorInField(root)) return;
      (firstField(root) ?? document.getElementById(props.titleId ?? `${base}-title`))?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);
  // Only text the person typed makes the form worth asking about before it closes; choosing a kind or a list item is not.
  const touched =
    (guided && guideHolds) ||
    label !== shown.current.label ||
    Object.keys(edits).length > 0 ||
    Object.values(pasted).some((v) => v.trim() !== "") ||
    (adding && project !== "") ||
    (capture && captureAddress.trim() !== "");
  const { onDirty } = props;
  useEffect(() => {
    onDirty?.(touched);
  }, [onDirty, touched]);

  useEffect(() => {
    let live = true;
    fresh().then(
      (fp) => live && setOpened((kept) => kept ?? fp),
      (err) => live && setProblem(problemText(err, t)),
    );
    return () => {
      live = false;
    };
    // Read once, when the form opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A source's own settings are read from the saved settings; without them only its name, schedule and on/off can change.
  const stored = (() => {
    if (!source || !settings.data) return undefined;
    const list = settings.data.items.find((i) => i.key === "watch.sources")?.value;
    if (!Array.isArray(list)) return undefined;
    const mine = list.find((entry) => typeof entry === "object" && entry !== null && (entry as { id?: unknown }).id === source.id);
    return mine ? ((mine as { settings?: unknown }).settings ?? {}) : undefined;
  })();
  useEffect(() => {
    if (storedWas.current === undefined) storedWas.current = stored;
  }, [stored]);
  const waitingForSettings = !adding && settings.isPending;
  // A mailbox's sent and archive folders are picked from the mailbox's own folders; where they can't be listed they stay text.
  const folders = useQuery({
    queryKey: ["watch-folders", source?.id],
    queryFn: () => api.watchFolders(source?.id ?? ""),
    enabled: !adding && source?.connector === "mailbox",
    retry: false,
    staleTime: 300_000,
  });
  const listed = folders.data?.folders;
  // A folder saved in the form mail servers use is shown, and saved from here on, as it is spelled.
  const asSpelled = (i: Item): Item => {
    const real = typeof i.value === "string" ? folders.data?.spelled?.[i.value] : undefined;
    return real && (i.key === "folder" || FOLDER_SETTINGS.includes(i.key)) ? { ...i, value: real } : i;
  };
  const withFolders = (list: Item[]): Item[] =>
    listed
      ? list.map(asSpelled).map((i) =>
          FOLDER_SETTINGS.includes(i.key) && i.type === "text"
            ? { ...i, type: "choice" as const, choices: "mailbox_folders", options: [...new Set([...listed, ...(i.value ? [String(i.value)] : [])])] }
            : i,
        )
      : list;
  const items = kind && !waitingForSettings && (adding || stored !== undefined) ? withFolders(adding ? kind.items : prefill(kind.items, stored)) : [];
  const { values, bad } = formValues(items, edits);
  // A secret typed here is sent apart from the settings, and replaces whatever the setting held.
  const typed = Object.fromEntries(Object.entries(pasted).filter(([key, value]) => value.trim() !== "" && items.some((i) => i.key === key)));
  const sent = Object.fromEntries(Object.entries(values).filter(([key]) => !(key in typed)));
  const secret = {
    local: setup.data?.local ?? true,
    held: Object.fromEntries((source?.secrets ?? []).map((x) => [x.field, { where: x.where, name: x.name }])),
    pasted,
    offerWhere: false,
    onPaste: (key: string, value: string) => {
      setPasted((all) => ({ ...all, [key]: value }));
      setFieldProblems((all) => (key in all ? {} : all));
    },
  };

  // The kinds are grouped by what they read (mail, calendars, folders, the rest), whoever provides them. A folder to read and
  // a capture folder are one card, "A folder": which of the two it is, is asked on the next step.
  const folderPair = available.some((k) => k.name === "folder") && available.some((k) => k.name === "capture");
  const groupOf = (k: Kind) =>
    (k.reads ?? []).includes("mail") ? "mail" : (k.reads ?? []).includes("calendar") ? "calendar" : k.name === "folder" || k.name === "capture" ? "folders" : "other";
  const groups = (() => {
    const order: Array<{ id: string; label: string; kinds: Kind[] }> = [];
    for (const k of available) {
      if (folderPair && k.name === "capture") continue;
      const id = groupOf(k);
      let group = order.find((g) => g.id === id);
      if (!group) {
        group = { id, label: t(`sources.group.${id}`), kinds: [] };
        order.push(group);
      }
      group.kinds.push(k);
    }
    const rank = ["mail", "calendar", "folders", "other"];
    return order.sort((a, b) => rank.indexOf(a.id) - rank.indexOf(b.id));
  })();
  /** The folder card stands for both folder kinds; it is checked whichever of the two is chosen. */
  const cardChecked = (k: Kind) => chosen === k.name || (folderPair && k.name === "folder" && chosen === "capture");

  // A kind with no line of its own says what it reads, so every card has a title and a line.
  const kindLine = (k: Kind) =>
    has(`sources.kind_desc.${k.name}`)
      ? t(`sources.kind_desc.${k.name}`)
      : (k.reads ?? []).includes("mail")
        ? t("sources.kind_desc.reads_mail")
        : (k.reads ?? []).includes("calendar")
          ? t("sources.kind_desc.reads_calendar")
          : undefined;
  const kindTitle = (k: Kind) => (has(`sources.kind.${k.name}`) ? t(`sources.kind.${k.name}`) : k.label);
  const everyOptions = everyChoices(Number(every));
  // A kind from an add-on that signs in as the person has a list of accounts to read: the only one is chosen already,
  // and with several one must be chosen. The source's own account stays in the list when it was signed out since.
  const accountList = kind?.accounts ?? null;
  const accountChoices = accountList ? [...new Set([...(accountList ?? []), ...(account ? [account] : [])])] : [];
  const accountChosen = accountList === null ? "" : account || (accountList.length === 1 ? accountList[0] : "");
  // A calendar can carry a color for its mark on the schedule, picked from a short named list.
  const calendarSource = source?.reads?.includes("calendar") ?? false;
  // The question "Whose work is on it?" is asked for a source whose kind starts as another group's, and for any source
  // being changed; a mailbox or calendar is the person's own to track and isn't asked.
  const isCalendar = (adding ? kind?.reads : source?.reads)?.includes("calendar") ?? false;
  const asksWhose = adding ? kind?.default_stance === "understand" : source?.stance != null;
  const whose: "follow" | "understand" = stanceChoice || (kind?.default_stance === "follow" ? "follow" : "understand");
  const mailSource = source?.reads?.includes("mail") ?? false;
  const accountMissing = accountList !== null && accountList.length > 1 && accountChosen === "";
  // Choosing a level less private than the one the connection has now is warned about before it is saved.
  const privacyRank: Record<string, number> = { open: 0, internal: 1, restricted: 2 };
  const lowering = !!source && level !== "" && (privacyRank[level] ?? 1) < (privacyRank[source.data_level ?? "internal"] ?? 1);
  const ready = kind !== undefined && !busy && bad.length === 0 && opened !== null && !accountMissing;

  /** After a refusal: what the person didn't touch takes what is saved now and is listed; what they typed stays. */
  const refreshForm = async (was: Source, of: Kind) => {
    try {
      const [list, view] = await Promise.all([
        client.fetchQuery({ queryKey: ["watch"], queryFn: api.watchSources, staleTime: 0 }),
        freshSettings(client),
      ]);
      const now = list.find((x) => x.id === was.id);
      if (!now) return;
      const saved = { label: now.label, every: now.every_minutes_set ? String(now.every_minutes) : "", author: now.author ?? "", account: now.account ?? "", color: now.color ?? "" };
      const out = reconcile<string>(shown.current, { label, every, author, account, color }, saved);
      setLabel(out.next.label);
      setEvery(out.next.every);
      setAuthor(out.next.author);
      setAccount(out.next.account);
      setColor(out.next.color);
      shown.current = saved;
      const lines: Refreshed[] = [];
      const words: Record<string, string> = { label: t("sources.field.label"), every: t("sources.field.every"), author: t("sources.field.author"), account: t("sources.field.account"), color: t("sources.field.color") };
      for (const key of out.refreshed) {
        const value =
          key === "every" ? everyText(now.every_minutes, tn) : key === "color" && now.color ? t(`sources.color.${now.color}`) : saved[key as keyof typeof saved] || t("settings.empty");
        lines.push({ label: words[key], value });
      }
      const list2 = view.items.find((i) => i.key === "watch.sources")?.value;
      const mine = Array.isArray(list2) ? list2.find((e) => typeof e === "object" && e !== null && (e as { id?: unknown }).id === was.id) : undefined;
      const storedNow = mine ? ((mine as { settings?: unknown }).settings ?? {}) : undefined;
      if (storedNow !== undefined) {
        for (const item of of.items) {
          const before = valueAt(storedWas.current ?? {}, item.key);
          const after = valueAt(storedNow, item.key);
          if (item.key in edits || JSON.stringify(before ?? null) === JSON.stringify(after ?? null)) continue;
          lines.push({ label: kind && has(`sources.field.${kind.name}.${item.key}`) ? t(`sources.field.${kind.name}.${item.key}`) : labelOf(item, t, has), value: settingWords.value(item, after) });
        }
        storedWas.current = storedNow;
      }
      setRefreshed({ lines, time: changedTime(view) });
    } catch {
      // Without the current list the form can't be refreshed; the next look at the screen finds the cause.
    }
  };

  const submit = async () => {
    if (!ready || !kind || opened === null) return;
    setBusy(true);
    setProblem("");
    setFieldProblems({});
    try {
      const fp = opened;
      const minutes = every === "" ? null : Number(every);
      const name = label.trim();
      if (mode.type === "add") {
        const saved = await api.addSource({
          connector: kind.name,
          label: name,
          ...(minutes !== null ? { every_minutes: minutes } : {}),
          project: project || null,
          author: author || null,
          ...(asksWhose ? { stance: whose } : {}),
          ...(isCalendar && holds !== "meetings" ? { holds } : {}),
          ...(accountList !== null && accountChosen ? { account: accountChosen } : {}),
          settings: nest(sent),
          ...(Object.keys(typed).length > 0 ? { secrets: typed } : {}),
          fingerprint: fp,
        });
        // With no AI account nothing added is read yet, so the toast says it waits rather than when it is read.
        await afterSave(saved, {
          message: noAiYet
            ? t("sources.added_toast_no_ai", { label: addedLabel(saved, name, kind.label) })
            : minutes !== null
              ? t("sources.added_toast", { label: addedLabel(saved, name, kind.label), every: everyText(minutes, tn) })
              : t("sources.added_toast_setting", { label: addedLabel(saved, name, kind.label) }),
        });
      } else {
        const saved = await api.changeSource(mode.source.id, {
          ...(name ? { label: name } : {}),
          ...(minutes !== null ? { every_minutes: minutes } : {}),
          author: author || null,
          ...(asksWhose && whose !== mode.source.stance ? { stance: whose } : {}),
          ...(isCalendar && holds !== (mode.source.holds ?? "meetings") ? { holds } : {}),
          ...(calendarSource ? { color: (color || null) as Source["color"] } : {}),
          ...(mailSource && capture !== (mode.source.capture ?? false) ? { capture } : {}),
          ...(mailSource && captureAddress.trim() !== (mode.source.capture_address ?? "") ? { capture_address: captureAddress.trim() } : {}),
          ...(level !== (mode.source.data_level_own ?? "") ? { data_level: (level || null) as Source["data_level_own"] } : {}),
          ...(accountList !== null && accountChosen ? { account: accountChosen } : {}),
          ...(items.length > 0 ? { settings: nest(sent) } : {}),
          ...(Object.keys(typed).length > 0 ? { secrets: typed } : {}),
          fingerprint: fp,
        });
        await afterSave(saved, { message: t("sources.changed_toast", { label: name || mode.source.label }) });
      }
      props.onDirty?.(false);
      props.onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // Said once, with what was typed kept; the next save is the person's own, on what is saved now.
        void client.invalidateQueries({ queryKey: ["settings"] });
        setProblem(t("settings.changed_since_opened"));
        try {
          setOpened(await fresh());
        } catch {
          // Without a current fingerprint the form can't save, and the next look at the settings finds the cause.
        }
        if (source && kind) await refreshForm(source, kind);
      } else if (err instanceof ApiError && err.field && err.detail && items.some((i) => i.key === err.field)) {
        setFieldProblems({ [err.field]: err.detail });
      } else {
        setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      }
      setBusy(false);
      // The button was disabled while it worked, which takes the cursor from it: a refusal sends it to the box it is about, or to
      // the form's first field, never to the page behind (done once the form is drawn again, below).
      setRefocus({ field: err instanceof ApiError ? (err.field ?? null) : null });
    }
  };

  const titleId = props.titleId ?? `${base}-title`;
  return (
    <form
      ref={formEl}
      className={props.titleId ? "source-form" : "panel source-form"}
      data-add-connection={adding ? "" : undefined}
      aria-labelledby={titleId}
      onSubmit={(e) => {
        e.preventDefault();
        if (showingDetails) void submit();
      }}
    >
      {!props.titleId && (
        <h3 id={titleId} tabIndex={-1} ref={heading}>
          {source ? t("sources.change_title", { label: source.label }) : t("sources.add_title")}
        </h3>
      )}
      {props.twoStep && adding && !given && (
        <p className="hint source-step" data-add-step="">
          {t(choosingKind ? "sources.step.kind" : "sources.step.details")}
        </p>
      )}
      {adding && !given && (!props.twoStep || choosingKind) && (
        <CheckboxGroup legend={t("sources.kind_title")}>
          {props.kindsFailed ? (
            <p className="problem-note">{t("sources.kinds_failed")}</p>
          ) : props.kinds === undefined ? (
            <Skeleton rows={1} />
          ) : available.length === 0 ? (
            <p className="hint">{t("sources.kinds_none")}</p>
          ) : (
            groups.map((group) => {
              const groupId = `${base}-group-${group.id || "core"}`;
              return (
                <FormBlock key={group.id} role="group" aria-labelledby={groups.length > 1 ? groupId : undefined}>
                  {groups.length > 1 && (
                    <GroupLabel as="p" id={groupId}>
                      {group.label}
                    </GroupLabel>
                  )}
                  <RadioCards>
                    {group.kinds.map((k) => (
                      <RadioCard
                        key={k.name}
                        name={`${base}-kind`}
                        value={k.name}
                        checked={cardChecked(k)}
                        onChange={() => {
                          if (!cardChecked(k)) setGuide("");
                          setPicked(k.name);
                          setEdits({});
                          setPasted({});
                          setProblem("");
                          setFieldProblems({});
                          // Choosing a card is the step: the next step opens at once, with a way back.
                          if (props.twoStep) setStep("details");
                        }}
                        title={kindTitle(k)}
                        description={kindLine(k)}
                      />
                    ))}
                  </RadioCards>
                </FormBlock>
              );
            })
          )}
        </CheckboxGroup>
      )}
      {showingDetails && adding && chosen === "mailbox" && !given && <MailServiceConnect onPick={setGuide} onConnected={props.onClose} onDirty={setGuideHolds} />}
      {showingDetails && kind && !guided && !listFirst && (
        <>
          <FormField id={`${base}-label`} label={t("sources.field.label")}>
            <input
              id={`${base}-label`}
              type="text"
              value={label}
              autoComplete="off"
              aria-describedby={`${base}-label-hint`}
              onChange={(e) => setLabel(e.target.value)}
            />
            <p className="hint" id={`${base}-label-hint`}>
              {t("sources.field.label_hint")}
            </p>
          </FormField>
          {adding && (kind.first_run === "baseline" || kind.first_run === "intake") && (
            <p className="hint" data-first-read="">
              {t(kind.first_run === "baseline" ? "sources.first_read_noted" : (kind.reads ?? []).includes("mail") ? "sources.first_read_intake" : "sources.first_read_other")}
            </p>
          )}
          {folderPair && (kind.name === "folder" || kind.name === "capture") && (
            <CheckboxGroup legend={t("sources.folder_own.title")} data-folder-own="">
              {(["folder", "capture"] as const).map((value) => (
                <label key={value} className="check-line">
                  <input type="radio" name={`${base}-folder-own`} value={value} checked={kind.name === value} onChange={() => setPicked(value)} />
                  <span>{t(`sources.folder_own.${value}`)}</span>
                </label>
              ))}
            </CheckboxGroup>
          )}
          {asksWhose && (
            <CheckboxGroup legend={t("sources.whose.title")} data-whose="">
              {(["understand", "follow"] as const).map((value) => (
                <label key={value} className="check-line">
                  <input type="radio" name={`${base}-whose`} value={value} checked={whose === value} onChange={() => setStanceChoice(value)} />
                  <span>{t(`sources.whose.${value}`)}</span>
                </label>
              ))}
              <p className="hint">{t("sources.whose.hint")}</p>
            </CheckboxGroup>
          )}
          {mailbox && (
            // What a part of a mailbox takes from it is changed on the mailbox; a sign-in given here goes to both.
            <p className="hint" data-part-of="">
              {t("sources.part_of", { label: mailbox.label })}
            </p>
          )}
          {accountList !== null && !mailbox && (
            <FormField id={`${base}-account`} label={t("sources.field.account")}>
              <Select
                id={`${base}-account`}
                value={accountChosen}
                aria-describedby={`${base}-account-hint`}
                onChange={(e) => setAccount(e.target.value)}
              >
                {accountChosen === "" && <option value="">{t("sources.field.choose_account")}</option>}
                {accountChoices.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </Select>
              <p className="hint" id={`${base}-account-hint`}>
                {t("sources.field.account_hint")}
              </p>
            </FormField>
          )}
          {items.length > 0 && (
            <CheckboxGroup legend={has(`sources.details.${kind.name}`) ? t(`sources.details.${kind.name}`) : t("sources.details")}>
              <ItemFields labelFor={(item) => (has(`sources.field.${kind.name}.${item.key}`) ? t(`sources.field.${kind.name}.${item.key}`) : undefined)} items={items} edits={edits} onEdit={(key, draft) => {
                  setEdits((all) => {
                    const next = { ...all, [key]: draft };
                    // A new mailbox's server follows the address typed, until the person types a server of their own.
                    if (adding && kind.name === "mailbox" && key === "user" && typeof draft === "string") {
                      const was = serverFromAddress(typeof all.user === "string" ? all.user : "");
                      const typed = typeof all.host === "string" && all.host !== "" && all.host !== was;
                      if (!typed) next.host = serverFromAddress(draft);
                    }
                    return next;
                  });
                  setFieldProblems((all) => (key in all ? {} : all));
                }}
                disabled={busy}
                idPrefix={`${base}-`}
                secret={secret}
                plain
                problems={fieldProblems}
              />
            </CheckboxGroup>
          )}
          {source && !mailbox && !justMe && (
            // Which sides this serves, changed here after setup as it was chosen there: each tick is saved at once.
            <SourceSides key={source.id} sources={[source]} label={source.label} personal={personalSide} sides={sideList} />
          )}
          <details className="more-options" data-more="">
            <summary>{t("sources.more")}</summary>
          <FormField id={`${base}-every`} label={t("sources.field.every")}>
            <Select id={`${base}-every`} value={every} onChange={(e) => setEvery(e.target.value)}>
              <option value="">{t("sources.every_setting")}</option>
              {everyOptions.map((n) => (
                <option key={n} value={String(n)}>
                  {everyText(n, tn)}
                </option>
              ))}
            </Select>
          </FormField>
          {adding && (projects.data ?? []).length > 0 && (
            <FormField id={`${base}-project`} label={t(justMe ? "sources.field.area" : "sources.field.project")}>
              <Select id={`${base}-project`} value={project} onChange={(e) => setProject(e.target.value)}>
                <option value="">{t(justMe ? "sources.field.no_area" : "sources.field.no_project")}</option>
                {placeOptions(projects.data ?? [], t)}
              </Select>
            </FormField>
          )}
          {isCalendar && (
            <FormField id={`${base}-holds`} label={t("sources.holds.title")}>
              <Select id={`${base}-holds`} value={holds} aria-describedby={`${base}-holds-hint`} onChange={(e) => setHolds(e.target.value as "meetings" | "absence")}>
                <option value="meetings">{t("sources.holds.meetings")}</option>
                <option value="absence">{t("sources.holds.absence")}</option>
              </Select>
              <p className="hint" id={`${base}-holds-hint`}>
                {t("sources.holds.hint")}
              </p>
            </FormField>
          )}
          {calendarSource && (
            <FormField id={`${base}-color`} label={t("sources.field.color")}>
              <Select id={`${base}-color`} value={color} aria-describedby={`${base}-color-hint`} onChange={(e) => setColor(e.target.value)}>
                <option value="">{t("sources.field.no_color")}</option>
                {CALENDAR_COLORS.map((name) => (
                  <option key={name} value={name}>
                    {t(`sources.color.${name}`)}
                  </option>
                ))}
              </Select>
              <p className="hint" id={`${base}-color-hint`}>
                {t("sources.field.color_hint")}
              </p>
            </FormField>
          )}
          {mailSource && (
            <CheckboxGroup legend={t("sources.capture.title")} data-capture="">
              <label className="check-line">
                <input type="checkbox" checked={capture} aria-describedby={`${base}-capture-hint`} onChange={(e) => setCapture(e.target.checked)} />
                <span>{t("sources.capture.everything")}</span>
              </label>
              <p className="hint" id={`${base}-capture-hint`}>
                {t("sources.capture.everything_hint")}
              </p>
              <FormField id={`${base}-capture-address`} label={t("sources.capture.address")}>
                <input
                  id={`${base}-capture-address`}
                  type="email"
                  autoComplete="off"
                  value={captureAddress}
                  aria-describedby={`${base}-capture-address-hint`}
                  onChange={(e) => setCaptureAddress(e.target.value)}
                />
                <p className="hint" id={`${base}-capture-address-hint`}>
                  {t("sources.capture.address_hint")}
                </p>
              </FormField>
            </CheckboxGroup>
          )}
          {source && !mailbox && (
            <FormField id={`${base}-level`} label={t("sources.field.level")}>
              <Select id={`${base}-level`} value={level} aria-describedby={`${base}-level-hint`} onChange={(e) => setLevel(e.target.value)}>
                <option value="">
                  {source.data_level_side_level
                    ? t("sources.field.level_side", { level: t(`sources.level.${source.data_level_side_level}`) })
                    : t("sources.field.level_usual")}
                </option>
                {(["open", "internal", "restricted"] as const).map((name) => (
                  <option key={name} value={name}>
                    {t(`sources.level.${name}`)}
                  </option>
                ))}
              </Select>
              <p className="hint" id={`${base}-level-hint`}>
                {t("sources.field.level_hint")}
              </p>
              {lowering && (
                <p className="problem-note" role="status" data-level-warning="">
                  {t("sources.level_warn", { level: t(`sources.level.${level}`).toLowerCase() })}
                </p>
              )}
            </FormField>
          )}
          {(authors.data?.length ?? 0) > 0 && (
            <FormField id={`${base}-author`} label={t("sources.field.author")}>
              <Select
                id={`${base}-author`}
                value={author}
                aria-describedby={`${base}-author-hint`}
                onChange={(e) => setAuthor(e.target.value)}
              >
                <option value="">{t("sources.field.no_author")}</option>
                {(authors.data ?? []).map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.kind === "you" ? t("sources.field.author_you", { name: a.name }) : a.name}
                  </option>
                ))}
              </Select>
              <p className="hint" id={`${base}-author-hint`}>
                {t("sources.field.author_hint")}
              </p>
            </FormField>
          )}
          </details>
          {waitingForSettings && <Skeleton rows={1} />}
        </>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <RefreshedLines lines={refreshed.lines} time={refreshed.time} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.cancel")}
        </Button>
        {choosingKind ? (
          // Choosing a card is the step; Continue is only for a kind that is already chosen (the one kind an add-on offers).
          kind && (
            <Button type="button" variant="primary" disabled={props.kindsFailed || busy} onClick={() => setStep("details")}>
              {t("sources.step.next")}
            </Button>
          )
        ) : (
          <>
            {props.twoStep && adding && !given && (
              <Button type="button" variant="quiet" onClick={() => setStep("kind")}>
                {t("sources.step.back")}
              </Button>
            )}
              {!guided && (
                <Button variant="primary" type="submit" disabled={!ready}>
                  {t(busy ? "sources.saving" : adding ? "sources.save_add" : "sources.save_change")}
                </Button>
            )}
          </>
        )}
      </Actions>
    </form>
  );
}
