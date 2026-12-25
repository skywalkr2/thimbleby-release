// The AI accounts that are set up, as one place (design 7.16). Above the rows, one line says who does the work and who
// stands in; each row says the account's role in words (does the work, backup, not used), the person's own name for it,
// what it covers, its state in words with a dot, and the one next step the state calls for. Everything else is in the
// row's menu: test, make this the main account, use as backup or stop, change models, replace the key, when the key
// ends, rename and remove. Making an account the main one keeps the one it replaces as its backup when that passes its
// check; an account stands in for a kind of work only once it passed its check for that work, with the cost shown first.
// Removing the account that does the work says in its toast what happens to the work, and Undo puts it back. The
// service's name comes from the catalog entry the account was made from; a key is never shown, only whether one is kept,
// and an account's id in the settings is never shown at all. Each row ends with one line of what its models can do
// (design 6.16), linking to the comparison grid; it shows only the short model name the person chose, never the model's own.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useAim } from "../lib/aim";
import { api, ApiError, type S } from "../lib/api";
import {
  accountName,
  accountPriceWords,
  ago,
  isOwnService,
  accountHeldWords,
  knownTiers,
  nextStep,
  orderAccounts,
  roleOf,
  stateOf,
  summarize,
  workShape,
  workWords,
  type Account,
  type Kind,
  type Shortfall,
} from "../lib/ai-accounts";
import { AccountRates } from "./AccountRates";
import { useAccountCheck, setAccountCheck } from "../lib/account-checks";
import { EVERYDAY, HARDER, modelsOf, planFor, useAccountActs, useConfirmAbove } from "../lib/ai-account-acts";
import { day, monthDay, noReset, wallWhen } from "../lib/dates";
import { useConnection } from "../lib/connection";
import { useMoney, useSmallMoney } from "../lib/money";
import { failedText, problemText } from "../lib/problem";
import { changedTime, reconcile, type Refreshed } from "../lib/refreshed";
import { asReference } from "../lib/secret-ref";
import { freshSettings, useFreshFingerprint } from "../lib/settings-save";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { AgentBilling } from "../ui/AgentBilling";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { Pill, type PillTone } from "../ui/Pill";
import { StateMark, needsYou, type StateTone } from "../ui/StateMark";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { Skeleton } from "../ui/Skeleton";
import { DialogFooter, ModalPanel, restoreFocus } from "./ModalPanel";
import { useSignInGuard, type RemovalResult } from "./ConfirmRemove";
import { RefreshedLines } from "./RefreshedLines";
import { RowMenu, type MenuAction } from "./RowMenu";
import { AccountCosts } from "./AiCosts";
import styles from "./AiAccounts.module.css";
import { DateField } from "../ui/DateField";
import { FormField } from "../ui/FormField";
import { ModelSelect } from "../ui/ModelSelect";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Actions } from "../ui/Actions";

type Mode = "key" | "models" | "expires" | "name" | "wait" | null;

/** The shortest and longest wait an account may be given, in seconds, as the API takes them. */
const WAIT = { min: 5, max: 3600 };

/** A value once it has stayed the same for a moment, so a price isn't asked for at every keystroke. */
function useSettled<T>(value: T, ms = 500): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** A sentence from the sheet with some of its words as elements (a name in bold): the template's placeholders are swapped for
 * markers and cut at them. */
function withNodes(template: string, nodes: Record<string, ReactNode>): ReactNode[] {
  const marks = new RegExp(`\\u0001(${Object.keys(nodes).join("|")})\\u0001`);
  return template.split(marks).map((part, i) => (i % 2 === 1 ? <span key={i}>{nodes[part]}</span> : part));
}

export function AiAccounts(props: {
  /** Whether keys can be pasted here; read from the setup when not given. */
  local?: boolean;
  /** The level of the section's heading: 2 when it is the heading of Settings' own section (it takes the cursor when the
   * section opens), 3 beside other settings, 4 inside a step of the setup guide. */
  level?: 2 | 3 | 4;
  /** Opens where a new account is added; the button shows only when given. */
  onAdd?: () => void;
  /** Opens the grid of what each account can do; the button and each row's "See all" show only when given. */
  onCompare?: () => void;
  /** The short form for a step of the setup guide: one card for each account, with what the person does there. The
   * summary of who does the work and who stands in, the skills line and the expert items of the menu are left to Settings. */
  compact?: boolean;
}) {
  const { t, tn } = useWords();
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  // A link that names an account (a paused one) takes the cursor to its row once the rows are drawn.
  useAim();
  const failure = useLoadFailure(accounts);
  const endpoints = useQuery({ queryKey: ["ai-endpoints"], queryFn: api.endpoints });
  // What each model can do; a list that didn't load leaves the rows without it.
  const skills = useQuery({ queryKey: ["ai-skills"], queryFn: api.aiSkills });
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup, enabled: props.local === undefined });
  const local = props.local ?? setup.data?.local ?? true;
  const offline = useConnection().offline;
  // Settings' own page shows rows in the place of the list while it loads, and a card with Try again when it didn't; a step
  // of the setup guide shows nothing, and says so quietly.
  if (!failure.failed && accounts.isPending) return props.compact ? null : <Skeleton shape="rows" rows={2} />;
  if (failure.failed || !accounts.data)
    return props.compact ? <p className="hint">{t("ai_accounts.load_failed")}</p> : <LoadFailed message={t("ai_accounts.load_failed")} onRetry={() => void accounts.refetch()} />;
  const list = accounts.data;
  const Heading = props.level === 4 ? "h4" : props.level === 2 ? "h2" : "h3";
  const kinds = endpoints.data ?? [];
  const kindOf = (a: Account) => kinds.find((k) => k.id === a.kind);
  const emptyRow = !props.compact && !!props.onAdd;
  return (
    <section className="ai-accounts" aria-labelledby="ai-accounts-title">
      <div className="heading">
        <Heading id="ai-accounts-title" {...(props.level === 2 ? { tabIndex: -1, "data-section-heading": "", "data-heading-shown": "" } : {})}>
          {t(props.level === 2 ? "settings.section.ai" : "ai_accounts.title")}
          {list.length > 0 && (
            <span className={styles.count} aria-label={tn("ai_accounts.count", list.length)}>
              {list.length}
            </span>
          )}
        </Heading>
        {(props.onCompare || props.onAdd) && !(emptyRow && list.length === 0) && (
          <Actions>
            {props.onCompare && list.length > 0 && (
              <Button onClick={props.onCompare}>{t("ai_accounts.compare")}</Button>
            )}
            {props.onAdd && (
              <Button variant="primary" disabled={offline} reason={t("settings.needs_connection")} onClick={props.onAdd}>
                {t("ai_accounts.add")}
              </Button>
            )}
          </Actions>
        )}
      </div>
      {list.length === 0 ? (
        emptyRow ? (
          // The page that keeps the assistant from working says so as a warning row, with the one way out beside it.
          <RowList aria-labelledby="ai-accounts-title" data-no-account="">
            <Row
              as="li"
              loop={false}
              state="warn"
              title={
                <StateMark tone="warn">{t("ai_accounts.none")}</StateMark>
              }
              meta={t("ai_accounts.none_meta")}
              primary={
                <Button variant="primary" disabled={offline} reason={t("settings.needs_connection")} onClick={props.onAdd}>
                  {t("ai_accounts.add")}
                </Button>
              }
            />
          </RowList>
        ) : (
          <p className="hint">{t("ai_accounts.none")}</p>
        )
      ) : (
        <>
          {!props.compact && <Summary accounts={list} kindOf={kindOf} onAddOne={props.onAdd} />}
          {!props.compact && <SwitchChecks accounts={list} kindOf={kindOf} />}
          <ul className={styles.list}>
            {orderAccounts(list).map((account) => (
              <AccountRow
                key={account.name}
                account={account}
                accounts={list}
                kind={kindOf(account)}
                kindOf={kindOf}
                local={local}
                skills={props.compact ? undefined : skills.data?.accounts.find((a) => a.name === account.name)}
                onCompare={props.onCompare}
                compact={props.compact}
              />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

/** The check that came with a switch, while it runs: how far it is, what it cost so far and Stop. One that stopped before the
 * end says why, with what it cost. */
function SwitchChecks(props: { accounts: Account[]; kindOf: (a: Account) => Kind | undefined }) {
  const { t } = useWords();
  const money = useMoney();
  const client = useQueryClient();
  const { push } = useToasts();
  const [stopping, setStopping] = useState<string | null>(null);
  const checks = useQuery({
    queryKey: ["ai-switches"],
    queryFn: api.aiSwitches,
    refetchInterval: (query) => (query.state.data?.some((c) => c.checking) ? 3000 : false),
  });
  const stop = async (tier: string) => {
    setStopping(tier);
    try {
      await api.stopSwitchCheck(tier);
    } catch (err) {
      push({ message: problemText(err, t), tone: "warn" });
    } finally {
      await client.invalidateQueries({ queryKey: ["ai-switches"] });
      setStopping(null);
    }
  };
  if (!checks.data?.length) return null;
  return (
    <div className={styles.checks} role="status" data-switch-checks="">
      {checks.data.map((c) => {
        const account = props.accounts.find((a) => a.name === c.account);
        const vars = { work: workWords([c.tier], t), name: account ? accountName(account, props.kindOf(account), t) : c.account };
        const spent = c.cost_unknown ? (c.checking || c.done > 0 ? t("ai_compare.spent_unknown") : "") : c.spent_usd == null || (!c.checking && c.spent_usd === 0) ? "" : t("ai_compare.spent", { amount: money(c.spent_usd) });
        const done = c.total > 0 ? t("ai_compare.done_of", { done: c.done, total: c.total }) : "";
        return (
          <div key={c.tier} className={styles.check}>
            <p className={styles.sentence}>
              {[t(c.checking ? "ai_accounts.check_running" : "ai_accounts.check_stopped", { ...vars, why: c.why ?? "" }), done, spent].filter(Boolean).join(" ")}
            </p>
            {c.checking && (
              <Button size="sm" loading={stopping === c.tier} aria-label={t("ai_accounts.check_stop_named", vars)} onClick={() => void stop(c.tier)}>
                {t("ai_compare.stop")}
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Why a configured account does not cover the work, one reason, before the account in use has failed. */
function shortLine(short: Shortfall[], t: (key: string, vars?: Record<string, string | number>) => string, bold: (a: Account) => ReactNode): ReactNode {
  const order = ["data", "unchecked", "content", "pictures", "voice"] as const;
  const present = new Set(short.flatMap((row) => row.whys));
  const why = order.find((item) => present.has(item));
  if (!why) return null;
  const task = why === "pictures" || why === "voice";
  const rows = short.filter((row) => row.whys.some((item) => (task ? item === "pictures" || item === "voice" : item === why)));
  const account = rows[0].account;
  const named = (key: string, vars: Record<string, string> = {}) => withNodes(t(key, { name: "\u0001name\u0001", ...vars }), { name: bold(account) });
  if (why === "data") return named("ai_accounts.summary.short.data");
  if (why === "unchecked") return named("ai_accounts.summary.short.unchecked");
  const work = workWords(rows.map((row) => row.tier), t);
  if (why === "content") return named("ai_accounts.summary.short.content", { work });
  const pictures = rows.some((row) => row.whys.includes("pictures"));
  const voice = rows.some((row) => row.whys.includes("voice"));
  const missing = t(pictures && voice ? "ai_accounts.summary.short.missing.both" : pictures ? "ai_accounts.summary.short.missing.pictures" : "ai_accounts.summary.short.missing.voice");
  return named("ai_accounts.summary.short.tasks", { work, missing });
}

/** Who does the work and who stands in, and whether every kind of work has a backup that can take it. */
function Summary(props: { accounts: Account[]; kindOf: (a: Account) => Kind | undefined; onAddOne?: () => void }) {
  const { t, tn } = useWords();
  const found = summarize(props.accounts);
  const name = (a: Account) => accountName(a, props.kindOf(a), t);
  const bold = (a: Account) => <strong>{name(a)}</strong>;
  const gap =
    found.gaps.length > 1
      ? t("ai_accounts.summary.gap.all")
      : t(found.gaps[0] === "routine" ? "ai_accounts.summary.gap.routine" : found.gaps[0] === "deep" ? "ai_accounts.summary.gap.deep" : "ai_accounts.summary.gap.other");
  return (
    <div className={styles.summary} role="group" aria-label={t("ai_accounts.summary.label")}>
      <p className={styles.sentence}>
        {found.mains.length === 0
          ? t("ai_accounts.summary.nobody")
          : found.mains.length === 1
            ? withNodes(t("ai_accounts.summary.does", { main: "\u0001main\u0001" }), { main: bold(found.mains[0].account) })
            : found.mains.map((m, i) => (
                <span key={m.account.name}>
                  {i > 0 && t("ai_accounts.summary.and")}
                  {withNodes(t("ai_accounts.summary.does_part", { main: "\u0001main\u0001", work: workWords(m.tiers, t) }), { main: bold(m.account) })}
                </span>
              ))}
        {found.mains.length > 0 && found.backups.length > 0 ? (
          <>
            {" "}
            <Icon name="arrow-right" size={14} />{" "}
            {withNodes(tn("ai_accounts.summary.backup", found.backups.length, { names: "\u0001names\u0001" }), {
              names: found.backups.map((b, i) => (
                <span key={b.name}>
                  {i > 0 && t("ai_accounts.summary.names")}
                  {bold(b)}
                </span>
              )),
            })}
          </>
        ) : (
          found.mains.length > 0 && t("ai_accounts.summary.end")
        )}
      </p>
      {found.mains.length > 0 && (
        <p className={styles.quiet}>
          {found.short.length > 0 && shortLine(found.short, t, bold)}
          {found.short.length > 0 && found.gaps.length > 0 && " "}
          {found.gaps.length === 0 && found.short.length === 0 && t("ai_accounts.summary.all_backed")}
          {found.gaps.length > 0 && gap}
          {found.gaps.length > 0 && props.onAddOne && (
            <>
              {" · "}
              <button type="button" className="link-button" onClick={props.onAddOne}>
                {t("ai_accounts.summary.add_one")}
              </button>
            </>
          )}
        </p>
      )}
    </div>
  );
}

/** How many kinds of work an account is good at, falls below the minimum on, or has no measurement for (an old one counts as none). */
function skillCounts(models: S["AiModelSkills"][]) {
  const kinds = new Map<string, "good" | "below" | "unknown">();
  for (const model of models) {
    for (const s of model.skills) {
      const counted = s.measured && s.pass_rate != null && !s.stale;
      const here = !counted ? "unknown" : s.below_min ? "below" : "good";
      const before = kinds.get(s.id);
      if (before === undefined || here === "good" || (here === "below" && before === "unknown")) kinds.set(s.id, here);
    }
  }
  const all = [...kinds.values()];
  return { total: all.length, good: all.filter((k) => k === "good").length, below: all.filter((k) => k === "below").length, unknown: all.filter((k) => k === "unknown").length };
}

function AccountRow(props: {
  account: Account;
  accounts: Account[];
  kind: Kind | undefined;
  kindOf: (a: Account) => Kind | undefined;
  local: boolean;
  skills?: S["AiAccountSkills"];
  onCompare?: () => void;
  compact?: boolean;
}) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const { push } = useToasts();
  const acts = useAccountActs();
  const freshFingerprint = useFreshFingerprint();
  const money = useMoney();
  // What a check costs is said as an amount however small it is ("about $0.0004"), never "under a cent" with no amount.
  const checkMoney = useSmallMoney();
  const confirmAbove = useConfirmAbove();
  const { account, kind } = props;
  const name = accountName(account, kind, t);
  const base = `ai-account-${account.name.replace(/[^A-Za-z0-9_-]/g, "-")}`;
  const [mode, setMode] = useState<Mode>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<S["AiTestResult"] | null>(null);
  const [key, setKey] = useState("");
  const [ends, setEnds] = useState("");
  const [wait, setWait] = useState("");
  const [label, setLabel] = useState("");
  const [models, setModels] = useState<Record<string, string>>({});
  const [harder, setHarder] = useState("");
  const [moveHarder, setMoveHarder] = useState(true);
  // What the form showed when it opened (or was last refreshed), so a refused save can tell which fields were touched,
  // and what it refreshed from what is saved now.
  const shown = useRef<{ label: string; models: Record<string, string> }>({ label: "", models: {} });
  const [refreshed, setRefreshed] = useState<{ lines: Refreshed[]; time: string }>({ lines: [], time: "" });
  // A check that would cost more than the person asked to be asked about waits for their go, with its cost on screen.
  const [gate, setGate] = useState<{ words: string; run: () => void } | null>(null);
  const guard = (usd: number | null | undefined, run: () => void) => {
    if (usd != null && usd > confirmAbove) setGate({ words: t("ai_accounts.over", { amount: money(usd), limit: money(confirmAbove) }), run });
    else run();
  };
  const primaryButton = useRef<HTMLButtonElement>(null);
  const firstField = useRef<HTMLInputElement>(null);
  const firstModel = useRef<HTMLButtonElement>(null);

  const role = roleOf(account);
  const backupFor = account.backup_for ?? [];
  const tiers = knownTiers(props.accounts);
  const allTiers = tiers.length ? tiers : ["routine", "deep"];
  const keyState = account.key_state ?? (account.has_key ? "saved" : "none");
  const { everyday, deep } = modelsOf(account);
  const shorts = Object.keys(account.models);
  const others = props.accounts.filter((a) => a.name !== account.name);
  const mains = others.filter((a) => a.used_for.length > 0);

  // The settings as they were when a form that edits what the row holds (its name, its models) opened: its typed values
  // were made from them, so its save sends this fingerprint and a change made since is refused, not overwritten.
  const opened = useRef<Promise<string> | null>(null);
  const baseline = () => {
    const read = freshFingerprint();
    read.catch(() => {});
    opened.current = read;
  };

  const open = (next: Exclude<Mode, null>) => {
    baseline();
    setProblem("");
    setKey("");
    setEnds(next === "expires" ? (account.credential_expires ?? "") : "");
    setWait(next === "wait" ? String(account.wait_seconds ?? "") : "");
    setLabel(next === "name" ? account.label || name : "");
    setHarder("");
    setMoveHarder(true);
    setModels({ ...account.models });
    shown.current = { label: account.label || name, models: { ...account.models } };
    setRefreshed({ lines: [], time: "" });
    setMode(next);
    restoreFocus(() => (next === "models" ? firstModel.current ?? firstField.current : firstField.current));
  };
  const close = () => {
    setMode(null);
    setProblem("");
    restoreFocus(() => primaryButton.current);
  };

  /** After a refusal: the fields nobody typed in take what is saved now and are listed; typed ones stay. */
  const refreshForm = async () => {
    try {
      const [list, view] = await Promise.all([
        client.fetchQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts, staleTime: 0 }),
        freshSettings(client),
      ]);
      const now = list.find((a) => a.name === account.name);
      if (!now) return;
      const flat = (label: string, all: Record<string, string>) => ({ label, ...Object.fromEntries(Object.entries(all).map(([k, v]) => [`model:${k}`, v])) });
      const out = reconcile(flat(shown.current.label, shown.current.models), flat(label, models), flat(now.label || accountName(now, props.kindOf(now), t), now.models));
      const untyped = (key: string) => out.next[key] ?? "";
      if (mode === "name") setLabel(untyped("label"));
      if (mode === "models") {
        setModels(Object.fromEntries(Object.keys(now.models).map((short) => [short, untyped(`model:${short}`)])));
      }
      shown.current = { label: now.label || accountName(now, props.kindOf(now), t), models: { ...now.models } };
      const wanted = mode === "name" ? ["label"] : mode === "models" ? Object.keys(now.models).map((k) => `model:${k}`) : [];
      setRefreshed({
        lines: out.refreshed
          .filter((key) => wanted.includes(key))
          .map((key) => ({ label: key === "label" ? t("ai_accounts.rename_label") : modelLabel(key.slice("model:".length)), value: now.models[key.slice("model:".length)] ?? (key === "label" ? now.label : "") })),
        time: changedTime(view),
      });
    } catch {
      // Without the current list the form can't be refreshed; the next look at the screen finds the cause.
    }
  };

  const fail = (err: unknown, fromForm = false) => {
    // A changed file means the lists are out of date: load them again, keeping what was typed.
    if (err instanceof ApiError && err.status === 409) {
      void client.invalidateQueries({ queryKey: ["settings"] });
      if (fromForm) {
        // Said once; the next save is the person's own, on what is saved now. What they didn't touch is refreshed.
        baseline();
        setProblem(t("settings.changed_since_opened"));
        void refreshForm();
        return;
      }
    }
    setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
  };

  /** Saves a change and reads it back with Undo; a refusal is said on the row. Returns whether it was saved. */
  const save = async (work: (fingerprint: string) => Promise<S["SettingsSaved"]>, message: string | (() => string), fromForm = false, onRefused?: () => void): Promise<boolean> => {
    setBusy(true);
    setProblem("");
    try {
      await acts.save(work, message, fromForm ? await opened.current! : undefined);
      return true;
    } catch (err) {
      if (onRefused && err instanceof ApiError && err.status === 428) {
        onRefused();
        return false;
      }
      fail(err, fromForm);
      return false;
    } finally {
      setBusy(false);
    }
  };

  // The backup that does this account's work when it is removed: one that stands in for all of it, else any that stands in for some.
  const heir = (() => {
    if (!account.used_for.length) return undefined;
    const backups = others.filter((a) => (a.backup_for ?? []).some((tier) => account.used_for.includes(tier)));
    return backups.find((a) => account.used_for.every((tier) => (a.backup_for ?? []).includes(tier))) ?? backups[0];
  })();
  // Taking away the account the assistant's work runs on (with no backup to take over) stops that work, so it is asked first.
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  const stopsWork = account.used_for.length > 0 && !heir;
  // When removing it deletes its saved key at once (no grace for Undo), it asks first and says the key is lost; a server
  // that finds so at the moment of removal asks too (one guard shared with the sources).
  const keyGoesAtOnce = !!account.removal_deletes_sign_in;
  const signIn = useSignInGuard();
  const attemptRemove = (yes: boolean) =>
    new Promise<RemovalResult>((done) => {
      void save(
        (fingerprint) => api.removeAccount(account.name, fingerprint, heir?.name, yes),
        () =>
          !account.used_for.length
            ? t("ai_accounts.removed", { name })
            : heir
              ? t("ai_accounts.removed_heir", { name, heir: accountName(heir, props.kindOf(heir), t) })
              : t("ai_accounts.removed_nobody", { name }),
        false,
        () => done("refused"),
      ).then(done);
    });
  const askWords = () => ({
    title: t("ai_accounts.remove_title", { name }),
    text: t(stopsWork ? "ai_accounts.remove_text_no_undo" : "ai_accounts.remove_only_text"),
    go: t("ai_accounts.remove_go_key"),
  });
  const remove = () => (stopsWork ? setConfirmingRemove(true) : signIn.remove(attemptRemove, askWords(), keyGoesAtOnce));
  const doRemove = () => signIn.remove(attemptRemove, askWords(), false, keyGoesAtOnce);

  const replaceKey = async () => {
    const pasted = key.trim();
    if (!pasted) return;
    const done = await save(
      (fingerprint) => {
        // A new key has its own end date: the one typed, else none is known, so the old key's date is dropped.
        const dates = ends ? { credential_expires: ends } : account.credential_expires ? { clear_credential_expires: true } : {};
        return api.changeAccount(account.name, props.local ? { fingerprint, key: pasted, ...dates } : { fingerprint, key_ref: asReference(pasted), ...dates });
      },
      t("ai_accounts.key_replaced", { name }),
    );
    if (done) {
      setKey("");
      close();
    }
  };

  const saveEnds = async () => {
    const done = await save(
      (fingerprint) => api.changeAccount(account.name, ends ? { fingerprint, credential_expires: ends } : { fingerprint, clear_credential_expires: true }),
      t(ends ? "ai_accounts.key_ends_saved" : "ai_accounts.key_ends_cleared", { name, date: ends ? day(ends) : "" }),
    );
    if (done) close();
  };

  const seconds = /^\d+$/.test(wait.trim()) ? Number(wait) : NaN;
  const saveWait = async () => {
    if (!(seconds >= WAIT.min && seconds <= WAIT.max)) return;
    const done = await save((fingerprint) => api.changeAccount(account.name, { fingerprint, wait_seconds: seconds }), t("ai_accounts.wait_saved", { name, seconds }));
    if (done) close();
  };

  const rename = async () => {
    const typed = label.trim();
    if (!typed) return;
    const done = await save((fingerprint) => api.changeAccount(account.name, { fingerprint, label: typed }), t("ai_accounts.renamed", { name: typed }), true);
    if (done) close();
  };

  const nextModels = () => {
    const next: Record<string, string> = {};
    for (const [short, id] of Object.entries(models)) next[short] = id.trim();
    if (harder.trim()) next[HARDER] = harder.trim();
    return next;
  };

  /** A backup that gains a harder model can move its harder-work backup there, once that model passed its check. */
  const offersHarderBackup = mode === "models" && backupFor.includes("deep") && !(HARDER in account.models) && harder.trim() !== "";

  /** Saves the typed models; with `check`, as a switch whose new choice is checked in the background. */
  const changeModels = async (check = false) => {
    let checking = false;
    const next = nextModels();
    const done = await save(
      async (fingerprint) => {
        if (!check) return api.changeAccount(account.name, { fingerprint, models: next });
        // The price was on the button, and one that needs a go was asked about first.
        const answer = await api.switchAndCheck(account.name, { fingerprint, models: next, confirmed: true });
        checking = answer.checking;
        return answer.saved;
      },
      () => t(checking ? "ai_accounts.switch_checking" : "ai_accounts.models_changed", { name }),
      true,
    );
    if (!done) return;
    if (offersHarderBackup && moveHarder) {
      try {
        const bad = await acts.standIn(account.name, [["deep", HARDER]], t("ai_accounts.harder_backup_set", { name }));
        if (bad) push({ message: t("ai_accounts.harder_backup_failed", { detail: bad.detail }), tone: "warn" });
      } catch (err) {
        fail(err);
        return;
      }
    }
    close();
  };

  const test = async () => {
    setTesting(true);
    setProblem("");
    setResult(null);
    try {
      const answer = await api.testAccount(account.name);
      // One answer for the account; a list is read by its first entry.
      setResult((Array.isArray(answer) ? answer[0] : answer) ?? null);
      void client.invalidateQueries({ queryKey: ["ai-accounts"] });
    } catch (err) {
      fail(err);
    } finally {
      setTesting(false);
    }
  };

  // Make this account do the assistant's work: everyday work on its first model, harder work on its harder one. With
  // `check`, as a switch whose new choice is checked in the background. The account it replaces stays as its backup when
  // it passes its own check, so a switch never leaves the work with nothing to fall back on.
  const takesWork = account.adapter !== "stub" && role !== "work" && shorts.length > 0 && keyState !== "missing";
  const useOffer = useQuery({
    queryKey: ["switch-estimate", account.name, "use", everyday, deep],
    queryFn: async () => api.switchEstimate(account.name, { fingerprint: await freshFingerprint(), use: { routine: everyday, deep } }),
    enabled: takesWork,
    staleTime: 5 * 60_000,
    retry: false,
  });
  const offeredUse = takesWork && useOffer.data?.offered === true;
  const makeMain = async (check = false) => {
    if (shorts.length === 0) return;
    // The ones it replaces are checked first, with what they did, so what is kept as a backup is known to work.
    const replaced: { account: Account; plan: [string, string][]; failed: S["AiTestResult"] | null }[] = [];
    setBusy(true);
    try {
      for (const prev of mains) {
        const plan = planFor(prev, prev.used_for).filter(([tier]) => !(prev.backup_for ?? []).includes(tier));
        replaced.push({ account: prev, plan, failed: plan.length ? await acts.failing(prev.name, plan) : null });
      }
    } catch {
      // A check that couldn't be made leaves the one it replaces out of the backups; the switch itself goes on.
    } finally {
      setBusy(false);
    }
    let checking = false;
    const done = await save(
      async (fingerprint) => {
        const body = { fingerprint, use: { routine: everyday, deep } };
        if (!check) return api.changeAccount(account.name, body);
        const answer = await api.switchAndCheck(account.name, { ...body, confirmed: true });
        checking = answer.checking;
        return answer.saved;
      },
      () => t(checking ? "ai_accounts.switch_checking" : "ai_accounts.used_for_work", { name }),
    );
    if (!done) return;
    for (const prev of replaced) {
      const prevName = accountName(prev.account, props.kindOf(prev.account), t);
      if (prev.failed || prev.plan.length === 0) {
        if (prev.failed) push({ message: t("ai_accounts.main_made_not_kept", { name, previous: prevName }), tone: "warn" });
        continue;
      }
      try {
        await acts.save(
          (fingerprint) => api.changeAccount(prev.account.name, { fingerprint, backup: Object.fromEntries(prev.plan) }),
          t("ai_accounts.main_made_kept", { name, previous: prevName }),
        );
      } catch (err) {
        fail(err);
      }
    }
  };

  // Stand in for the account that does the work: each kind of work it doesn't back up yet is checked with its exact
  // settings on the model it would use, and the account is added only when every check passed.
  const backupPlan = planFor(account, ["routine", "deep"]).filter(([tier]) => !backupFor.includes(tier));
  const backsUp = account.adapter !== "stub" && role === "none" && shorts.length > 0 && mains.length > 0 && backupPlan.length > 0 && (keyState === "saved" || (kind !== undefined && !kind.needs_key));
  const makeBackup = async () => {
    setTesting(true);
    setProblem("");
    setResult(null);
    try {
      const bad = await acts.standIn(account.name, backupPlan, t("ai_accounts.backup_set", { name }));
      if (bad) setResult(bad);
    } catch (err) {
      fail(err);
    } finally {
      setTesting(false);
    }
  };
  const stopBackup = () => void save((fingerprint) => api.changeAccount(account.name, { fingerprint, stop_backup: true }), t("ai_accounts.backup_stopped", { name }));

  // A change of model on an account that does work is a switch too; its price is asked for once the typing settles.
  const typedModels = useSettled(mode === "models" ? JSON.stringify(nextModels()) : "");
  const worksNow = account.used_for.length > 0;
  const typedBlank = Object.values(JSON.parse(typedModels || "{}") as Record<string, string>).some((v) => v === "");
  const modelsOffer = useQuery({
    queryKey: ["switch-estimate", account.name, "models", typedModels],
    queryFn: async () => api.switchEstimate(account.name, { fingerprint: await freshFingerprint(), models: JSON.parse(typedModels) as Record<string, string> }),
    enabled: mode === "models" && worksNow && typedModels !== "" && !typedBlank,
    staleTime: 5 * 60_000,
    retry: false,
  });
  const checkLabel = (offer: S["AiSwitchEstimate"] | undefined) =>
    offer?.usd == null ? t("ai_accounts.switch_check") : t("ai_accounts.switch_check_cost", { amount: checkMoney(offer.usd) });
  /** A switch whose check needs the person's go says why first: what it costs, or that nobody can tell. */
  const askFirst = (offer: S["AiSwitchEstimate"] | undefined, run: () => void) => {
    if (!offer?.offered || !offer.needs_go) return run();
    const { usd } = offer;
    const left = offer.left_today_usd ?? 0;
    const words =
      usd == null
        ? t("ai_accounts.over_unknown")
        : usd > left
          ? t("ai_accounts.over_left", { amount: money(usd), left: money(left) })
          : t("ai_accounts.over", { amount: money(usd), limit: money(offer.confirm_above_usd ?? confirmAbove) });
    setGate({ words, run });
  };
  const switchNote = (offer: S["AiSwitchEstimate"] | undefined) => (offer?.offered ? checkLabel(offer) : undefined);
  const backupNote = account.check_usd == null ? t("ai_accounts.backup_note_free") : t("ai_accounts.backup_note", { amount: checkMoney(account.check_usd) });

  const state = stateOf(account, kind, allTiers);
  // The checks that went on after the account was added, and where the choice to use it without one passing is open: an account
  // that isn't doing the work, whose check failed, and that the person hasn't accepted yet.
  const running = useAccountCheck(account.name);
  const failedCheck = running?.accepted && account.accepted_unchecked ? null : (running?.failed ?? null);
  const checkRefusal = failedCheck?.result?.reason === "model_retired" ? failedCheck.result : null;
  const whyFailed = checkRefusal ? t("ai_accounts.retired", { work: checkRefusal.work ? workWords([checkRefusal.work], t) : t("ai_accounts.work.every") }) : (failedCheck?.detail ?? "");
  const acceptUnprotected = () =>
    void save(
      (fingerprint) => api.saveSettings({ changes: { [`ai.providers.${account.name}.accepted_unencrypted`]: true }, reset: [], fingerprint }),
      t("ai_accounts.unprotected.accepted", { name }),
    );
  const canUseAnyway = role !== "work" && !account.accepted_unchecked && !running?.running && (state.kind === "failed" || !!failedCheck) && shorts.length > 0;
  // The choice and the work it gives are one change, so one Undo takes back both and the question is asked again.
  const useAnyway = () => {
    const plan = planFor(account, ["routine", "deep"]).filter(([tier]) => !backupFor.includes(tier));
    void save(
      (fingerprint) => api.changeAccount(account.name, { fingerprint, accept_unchecked: true, backup: Object.fromEntries(plan) }),
      t("ai_check.use_anyway_done", { name }),
    ).then((done) => done && running && setAccountCheck(account.name, { ...running, accepted: true }));
  };
  const next = nextStep(state.kind);
  const now = new Date();
  const stateText = (() => {
    // Between its save and its result an account is being checked, never "not tested yet".
    if (running?.running && ["untested", "unconfirmed", "needs_check"].includes(state.kind)) return t("ai_step.checking");
    switch (state.kind) {
      case "missing":
        return account.key_where ? t("ai_accounts.key_missing", { where: account.key_where }) : t("ai_accounts.key_missing_plain");
      case "no_key":
        return t("ai_accounts.state.no_key");
      case "failed":
        return workShape(state.tiers) === "both" ? t("ai_accounts.state.failed_all") : t("ai_accounts.state.failed", { work: workWords(state.tiers, t) });
      case "paused":
        if (account.hold_cause) return t("ai_accounts.state.held", accountHeldWords(t, account.hold_cause, account.label || account.name));
        if (noReset(account.paused_until)) return t(account.subscription ? "ai_accounts.state.paused_plan" : "ai_accounts.state.paused_credit");
        return t("ai_accounts.state.paused", { time: account.paused_until ? wallWhen(account.paused_until) : "" });
      case "ending":
        return t("ai_accounts.state.ending", { date: monthDay(account.credential_expires) });
      case "ready": {
        const when = ago(account.answered_at ?? "", now, t);
        if ((account.spent_today_usd ?? 0) > 0) return t("ai_accounts.state.ready_cost", { ago: when, amount: money(account.spent_today_usd ?? 0) });
        return (account.equivalent_today_usd ?? 0) > 0
          ? t("ai_accounts.state.ready_estimate", { ago: when, amount: money(account.equivalent_today_usd ?? 0) })
          : t("ai_accounts.state.ready", { ago: when });
      }
      case "failing": {
        const when = ago(account.readiness?.failure_at ?? "", now, t);
        return workShape(state.tiers) === "both" || !state.tiers.length
          ? t("ai_accounts.state.failing_all", { ago: when })
          : t("ai_accounts.state.failing", { work: workWords(state.tiers, t), ago: when });
      }
      case "needs_check":
        return t("ai_accounts.state.needs_check");
      case "checked_since_failure":
        return t("ai_accounts.state.checked_since_failure", { date: monthDay(account.checked_at) });
      case "unconfirmed": {
        const last = account.readiness?.last_success_at;
        if (account.readiness?.network) return t("ai_accounts.state.unconfirmed_offline", { date: last ? monthDay(last) : "" });
        return last ? t("ai_accounts.state.unconfirmed", { date: monthDay(last) }) : t("ai_accounts.state.untested");
      }
      case "checked":
        return state.tiers.length
          ? t("ai_accounts.state.checked", { work: workWords(state.tiers, t), date: monthDay(account.checked_at) })
          : t("ai_accounts.state.checked_all", { date: monthDay(account.checked_at) });
      default:
        return t("ai_accounts.state.untested");
    }
  })();
  const identityText = account.identity_changed_to
    ? t("ai_accounts.identity.changed", { account: account.identity_changed_to })
    : account.runs_as
      ? t("ai_accounts.identity.runs_as", { account: account.runs_as })
      : account.identity_unknown
        ? t("ai_accounts.identity.unknown", { reason: account.identity_unknown })
        : "";
  const worry = ["missing", "no_key", "failed", "paused", "ending", "failing", "needs_check"].includes(state.kind);
  // The account's state is a dot and a word in its meta (an icon, an edge and a tint when it needs the person): an account that
  // can't work is a danger, one that is paused or ending a warning.
  const stateTone: StateTone = !worry ? (state.kind === "untested" ? "neutral" : "ok") : ["missing", "no_key", "failed"].includes(state.kind) ? "danger" : "warn";

  // Where what it reads goes comes from the account's own address, never from its kind's name (design 6.16).
  const pathWords =
    !account.data_path
      ? ""
      : account.data_path === "local"
        ? t("ai_accounts.path.local")
        : account.data_path === "remote"
          ? account.data_path_detail === "network"
            ? t("ai_accounts.path.network")
            : t("ai_accounts.path.service", { host: account.data_path_host ?? "" })
          : t("ai_accounts.path.unknown");
  const kindWords = !kind || kind.local ? "" : kind.needs_key ? t("ai_accounts.kind.paid") : kind.program ? t("ai_accounts.kind.app") : "";
  // What it does for the assistant, in a sentence: from its role and the kinds of work it takes.
  const covers = role === "work" ? t(`ai_accounts.does.${workShape(account.used_for) === "both" && account.splits_work ? "both_split" : workShape(account.used_for)}`) : role === "backup" ? t(`ai_accounts.backs.${workShape(backupFor)}`) : t("ai_accounts.does.none");
  const keyEnds = account.credential_expires && !account.key_ending ? t("ai_accounts.key_ends_quiet", { date: monthDay(account.credential_expires) }) : "";
  // What it may see and whether its cost can be estimated: stated on the row for a saved, off or on account alike.
  const takesWords =
    account.content_levels === undefined
      ? ""
      : account.content_levels === null
        ? t("ai_accounts.takes.every")
        : account.content_levels.length === 0
          ? t("ai_accounts.takes.none")
          : t("ai_accounts.takes.some", { levels: account.content_levels.join(", ") });
  const priceWords = accountPriceWords(account.price, t, money);
  const metaLine = [covers, isOwnService(kind) ? "" : kind?.name, kindWords, pathWords, takesWords, priceWords, keyEnds].filter(Boolean).join(" · ");
  const pillTone: PillTone = role === "work" ? "need" : "neutral";

  const counts = props.skills ? skillCounts(props.skills.models) : null;
  // Until a kind of work has a result the row says so, with a button to measure, rather than "Good at 0 of 14".
  const unmeasured = !!counts && counts.total > 0 && counts.good + counts.below === 0;
  const skillLine =
    counts && counts.total > 0 && !unmeasured
      ? [
          counts.good === counts.total && counts.below === 0 && counts.unknown === 0
            ? t("ai_skills.summary_all", { total: counts.total })
            : t("ai_skills.summary", { good: counts.good, total: counts.total }),
          counts.below > 0 ? tn("ai_skills.summary_below", counts.below) : "",
          counts.unknown > 0 ? t("ai_skills.summary_unmeasured", { n: counts.unknown }) : "",
        ]
          .filter(Boolean)
          .join(" · ")
      : "";

  /** Measures this account: when it would cost more than the person asked to be asked about, the compare page shows the cost
   * and asks; otherwise it starts at once. */
  const measureNow = async () => {
    try {
      const estimate = await api.measureEstimate(account.name);
      if (estimate.needs_go) {
        props.onCompare?.();
        return;
      }
      const started = await api.measure(account.name, { confirmed: false });
      await client.invalidateQueries({ queryKey: ["ai-skills"] });
      push({ message: started.started.length ? t("ai_compare.started") : t("ai_compare.nothing") });
    } catch (err) {
      push({ message: failedText(err, t), tone: "warn" });
    }
  };

  // The models the account's service offers, read the way setup reads them, with the account's own saved key.
  const listed = useQuery({
    queryKey: ["account-models", account.name],
    queryFn: () => api.aiModels({ endpoint: account.kind ?? "", account: account.name }),
    enabled: mode === "models",
    staleTime: 60_000,
    retry: false,
  });
  const listedModels = listed.data?.models ?? [];
  const listProblem = listed.isError ? (listed.error instanceof ApiError && listed.error.detail ? listed.error.detail : t("ai_accounts.models_unread")) : (listed.data?.problem ?? "");
  // Typing a model's name is the fallback, with the reason: the list couldn't be read, or this account lists none.
  const typeIt = !listed.isPending && (listed.isError || listedModels.length === 0);
  const currentModels = Object.values(account.models);
  const modelLabel = (short: string) =>
    short === EVERYDAY ? t("ai_accounts.model_everyday") : short === HARDER ? t("ai_accounts.model_harder") : t("ai_accounts.model_other", { short });
  const modelsChanged = harder.trim() !== "" || Object.entries(models).some(([short, id]) => id.trim() !== (account.models[short] ?? ""));
  const modelsBlank = Object.values(models).some((id) => id.trim() === "");
  const offeredModels = worksNow && modelsChanged && !modelsBlank && modelsOffer.data?.offered === true;
  const examplesId = `${base}-examples`;
  // A check that stopped on a model the service no longer offers is said in words about the kind of work, never by the
  // model's name, and offers the next model the service's own list says fits, in one step.
  const refusal = result && !result.ok && result.reason === "model_retired" ? result : checkRefusal;
  const refusedWork = refusal ? (refusal.work ? workWords([refusal.work], t) : t("ai_accounts.work.every")) : "";
  const refusalText = refusal ? t("ai_accounts.retired", { work: refusedWork }) : "";
  const resultText = result
    ? result.ok
      ? t("ai_accounts.test_ok")
      : refusal === result
        ? refusalText
        : result.detail
          ? t("ai_accounts.test_failed", { detail: result.detail })
          : t("ai_accounts.test_failed_plain")
    : "";
  /** Saves the next model in place of the refused one (with Undo, through the account change every other edit uses),
   * then checks that kind of work again. */
  const replaceRefused = async () => {
    const short = refusal?.model_short;
    const nextId = refusal?.next_model;
    if (!refusal || !short || !nextId) return;
    const work = refusal.work ?? undefined;
    const done = await save((fingerprint) => api.changeAccount(account.name, { fingerprint, models: { ...account.models, [short]: nextId } }), () => t("ai_accounts.model_replaced", { name, work: refusedWork }));
    if (!done) return;
    setTesting(true);
    setResult(null);
    try {
      const again = (await api.testAccount(account.name, work, short))[0] ?? null;
      setResult(again);
      setAccountCheck(account.name, again && !again.ok ? { running: null, failed: { detail: again.detail ?? "", tiers: work ? [work] : [], result: again } } : null);
      void client.invalidateQueries({ queryKey: ["ai-accounts"] });
    } catch (err) {
      fail(err);
    } finally {
      setTesting(false);
    }
  };
  const replaceOffer = refusal && (
    <Actions align="end" data-refusal="">
      {refusal.next_model ? (
        <Button size="sm" variant="primary" disabled={busy || testing} aria-label={t("ai_accounts.retired_use_next_named", { name, work: refusedWork })} onClick={() => void replaceRefused()}>
          {t("ai_accounts.retired_use_next")}
        </Button>
      ) : (
        <p className="hint">{t("ai_accounts.retired_none")}</p>
      )}
    </Actions>
  );
  const onlyMain = role === "work" && !heir;
  const extras = mode !== null || !!problem || testing || !!result || !!gate;

  const actions: MenuAction[] = [
    { id: "test", label: t("ai_accounts.test"), run: () => void test(), disabled: testing || busy },
    ...(takesWork
      ? [
          { id: "main", label: t("ai_accounts.make_main"), note: switchNote(useOffer.data), run: () => askFirst(useOffer.data, () => void makeMain(offeredUse)), disabled: busy },
          ...(offeredUse ? [{ id: "main-plain", label: t("ai_accounts.switch_without_check"), run: () => void makeMain(false), disabled: busy }] : []),
        ]
      : []),
    ...(backsUp ? [{ id: "backup", label: t("ai_accounts.use_as_backup"), note: backupNote, run: () => guard(account.check_usd, () => void makeBackup()), disabled: testing || busy }] : []),
    ...(canUseAnyway ? [{ id: "use-anyway", label: t("ai_check.use_anyway"), note: t("ai_check.use_anyway_hint"), run: useAnyway, disabled: busy }] : []),
    ...(role === "backup" ? [{ id: "stop-backup", label: t("ai_accounts.stop_backup"), run: stopBackup, disabled: busy }] : []),
    ...(props.compact ? [] : [{ id: "models", label: t("ai_accounts.change_models"), run: () => open("models") }]),
    { id: "key", label: t("ai_accounts.replace_key"), run: () => open("key") },
    ...(props.compact ? [] : [{ id: "expires", label: t("ai_accounts.key_ends_set"), run: () => open("expires") }]),
    ...(props.compact ? [] : [{ id: "wait", label: t("ai_accounts.wait_set"), run: () => open("wait") }]),
    { id: "name", label: t("ai_accounts.rename"), run: () => open("name") },
    { id: "remove", danger: true, label: onlyMain ? t("ai_accounts.remove_no_account") : t("ai_accounts.remove"), run: remove, disabled: busy },
  ];

  const nextButton =
    next.step === null ? undefined : next.step === "add_key" ? (
      <Button size="sm" variant="primary" data-key="primary" ref={primaryButton} aria-label={t("ai_accounts.add_key_named", { name })} onClick={() => open("key")}>
        {t("ai_accounts.add_key")}
      </Button>
    ) : (
      <Button
        size="sm"
        variant={next.primary ? "primary" : "secondary"}
        data-key="primary"
        ref={primaryButton}
        disabled={testing || busy}
        aria-label={t(next.step === "see_why" ? "ai_accounts.see_why_named" : "ai_accounts.test_named", { name })}
        onClick={() => void test()}
      >
        {t(testing ? "ai_accounts.testing" : next.step === "see_why" ? "ai_accounts.see_why" : "ai_accounts.test")}
      </Button>
    );

  return (
    <>
    <Row
      state={needsYou(stateTone) ? stateTone : undefined}
      pill={<Pill tone={pillTone}>{t(`ai_accounts.role.${role}`)}</Pill>}
      title={<span id={`${base}-title`}>{name}</span>}
      aria-labelledby={`${base}-title`}
      meta={
        <>
          {metaLine && <span className={styles.meta}>{metaLine}</span>}
          <span className={`${styles.meta} ${styles.state}`} data-tone={worry ? "warn" : "ok"}>
            <StateMark tone={stateTone}>{stateText}</StateMark>
          </span>
          {identityText && (
            <span className={styles.meta} data-tone={account.identity_changed_to || (!account.runs_as && account.identity_unknown) ? "warn" : "ok"} data-identity="" title={account.runs_as_how ?? undefined}>
              {identityText}
            </span>
          )}
          {running?.running && (
            <span className={styles.meta} data-tone="ok" data-checking="">
              {t("ai_check.checking", { work: workWords([running.running], t) })}
            </span>
          )}
          <AccountRates price={account.price} />
          {role === "backup" && mains.length > 0 && !running?.running && (
            <span className={styles.meta} data-tone="ok">
              {t("ai_check.backs_up", { main: mains.map((m) => accountName(m, props.kindOf(m), t)).join(", ") })}
            </span>
          )}
          {unmeasured && (
            <span className={styles.skills} data-not-measured="">
              {t("ai_skills.not_measured_yet")}{" "}
              <button type="button" className="link-button" aria-label={t("ai_skills.measure_named", { name })} onClick={() => void measureNow()}>
                {t("ai_skills.measure")}
              </button>
            </span>
          )}
          {skillLine && (
            <span className={styles.skills}>
              {skillLine}
              {props.onCompare && (
                <>
                  {" · "}
                  <button type="button" className="link-button" aria-label={t("ai_skills.see_all_named", { name })} onClick={props.onCompare}>
                    {t("ai_skills.see_all")}
                  </button>
                </>
              )}
            </span>
          )}
        </>
      }
      primary={nextButton}
      menu={<RowMenu label={name} actions={actions} />}
    >
      {whyFailed && (
        <div className={styles.outcome} role="status" aria-live="polite">
          <p className={styles.bad}>{t("ai_check.failed", { detail: whyFailed })}</p>
          {checkRefusal && refusal !== result && replaceOffer}
          {canUseAnyway && (
            <>
              <p className="hint">{t("ai_check.use_anyway_hint")}</p>
              <Actions align="end">
                <Button size="sm" disabled={busy} onClick={useAnyway}>
                  {t("ai_check.use_anyway")}
                </Button>
              </Actions>
            </>
          )}
        </div>
      )}
      {account.unprotected && (
        <div className={styles.outcome} data-unprotected={account.unprotected}>
          <p className={styles.bad}>{t(`ai_accounts.unprotected.${account.unprotected}`)}</p>
          {account.unprotected === "network" && (
            <Actions align="end">
              <Button size="sm" disabled={busy} aria-label={t("ai_accounts.unprotected.accept_named", { name })} onClick={acceptUnprotected}>
                {t("ai_accounts.unprotected.accept")}
              </Button>
            </Actions>
          )}
        </div>
      )}
      {!props.compact && <AccountCosts account={account} local={props.local} />}
      {account.adapter === "cli-agent" && (
        <AgentBilling
          id={`agent-billing-${account.name}`}
          value={account.flat_rate ?? null}
          disabled={busy}
          onChange={(answer) =>
            void save(
              (fingerprint) =>
                api.saveSettings({
                  changes: answer === null ? {} : { [`ai.providers.${account.name}.flat_rate`]: answer },
                  reset: answer === null ? [`ai.providers.${account.name}.flat_rate`] : [],
                  fingerprint,
                }),
              t(answer === null ? "agent_billing.cleared" : answer ? "agent_billing.saved_subscription" : "agent_billing.saved_key", { name }),
            )
          }
        />
      )}
      <div className={styles.forms} hidden={!extras}>
        <RefreshedLines lines={refreshed.lines} time={refreshed.time} />
        {mode === "name" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void rename();
            }}
          >
            <label htmlFor={`${base}-label`}>{t("ai_accounts.rename_label")}</label>
            <input id={`${base}-label`} ref={firstField} type="text" value={label} autoComplete="off" aria-describedby={`${base}-label-hint`} onChange={(e) => setLabel(e.target.value)} />
            <p className="hint" id={`${base}-label-hint`}>
              {t("ai_accounts.rename_hint")}
            </p>
            <Actions align="end">
              <Button variant="quiet" disabled={busy} onClick={close}>
                {t("ai_accounts.cancel")}
              </Button>
              <Button variant="primary" type="submit" disabled={busy || label.trim() === "" || label.trim() === name}>
                {t(busy ? "ai_accounts.saving" : "ai_accounts.save")}
              </Button>
            </Actions>
          </form>
        )}
        {mode === "wait" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void saveWait();
            }}
          >
            <label htmlFor={`${base}-wait`}>{t("ai_accounts.wait_label")}</label>
            <input id={`${base}-wait`} ref={firstField} type="number" inputMode="numeric" min={WAIT.min} max={WAIT.max} step={1} value={wait} aria-describedby={`${base}-wait-hint`} onChange={(e) => setWait(e.target.value)} />
            <p className="hint" id={`${base}-wait-hint`}>
              {t(account.adapter === "cli-agent" ? "ai_accounts.wait_hint_program" : "ai_accounts.wait_hint", WAIT)}
            </p>
            <Actions align="end">
              <Button variant="quiet" disabled={busy} onClick={close}>
                {t("ai_accounts.cancel")}
              </Button>
              <Button variant="primary" type="submit" disabled={busy || !(seconds >= WAIT.min && seconds <= WAIT.max) || seconds === account.wait_seconds}>
                {t(busy ? "ai_accounts.saving" : "ai_accounts.save")}
              </Button>
            </Actions>
          </form>
        )}
        {mode === "expires" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void saveEnds();
            }}
          >
            <label htmlFor={`${base}-ends`}>{t("ai_accounts.key_ends_label")}</label>
            <DateField id={`${base}-ends`} ref={firstField} value={ends} onChange={(e) => setEnds(e.target.value)} aria-describedby={`${base}-ends-hint`} />
            <p className="hint" id={`${base}-ends-hint`}>
              {t("ai_accounts.key_ends_hint")}
            </p>
            <Actions align="end">
              <Button variant="quiet" disabled={busy} onClick={close}>
                {t("ai_accounts.cancel")}
              </Button>
              <Button variant="primary" type="submit" disabled={busy || ends === (account.credential_expires ?? "")}>
                {t(busy ? "ai_accounts.saving" : "ai_accounts.save")}
              </Button>
            </Actions>
          </form>
        )}
        {mode === "key" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void replaceKey();
            }}
          >
            <label htmlFor={`${base}-key`}>{t(props.local ? "ai_accounts.new_key" : "welcome.ai.key_where")}</label>
            <input
              id={`${base}-key`}
              ref={firstField}
              type={props.local ? "password" : "text"}
              value={key}
              autoComplete="off"
              spellCheck={false}
              placeholder={props.local ? undefined : "env:NAME"}
              aria-describedby={`${base}-key-hint`}
              onChange={(e) => setKey(e.target.value)}
            />
            <p className="hint" id={`${base}-key-hint`}>
              {t(props.local ? "ai_accounts.new_key_hint" : "welcome.ai.key_where_hint")}
            </p>
            <label htmlFor={`${base}-key-ends`}>{t("ai_accounts.key_ends_label")}</label>
            <DateField id={`${base}-key-ends`} value={ends} onChange={(e) => setEnds(e.target.value)} />
            <Actions align="end">
              <Button variant="quiet" disabled={busy} onClick={close}>
                {t("ai_accounts.cancel")}
              </Button>
              <Button variant="primary" type="submit" disabled={busy || key.trim() === ""}>
                {t(busy ? "ai_accounts.checking_key" : "ai_accounts.save")}
              </Button>
            </Actions>
          </form>
        )}
        {mode === "models" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!modelsChanged || modelsBlank) return;
              // A price on the button is the asking; one nobody can tell, or more than is left today, is asked about first.
              const { usd, left_today_usd: left } = modelsOffer.data ?? {};
              const priced = usd != null && usd <= (left ?? usd);
              if (offeredModels && !priced) askFirst(modelsOffer.data, () => void changeModels(true));
              else void changeModels(offeredModels);
            }}
          >
            <CheckboxGroup legend={t("ai_accounts.models_title", { name })}>
              {!typeIt && listed.data?.examples_only && <p className="hint">{t("ai_accounts.models_examples")}</p>}
              {typeIt && (
                <div role="status">
                  <p className="hint">{listProblem || t("ai_accounts.models_not_listed")}</p>
                  <p className="hint">{t("ai_accounts.models_type_it")}</p>
                  {listed.isError || listProblem ? (
                    <Button variant="quiet" disabled={listed.isFetching} onClick={() => void listed.refetch()}>
                      {t("ai_accounts.models_retry")}
                    </Button>
                  ) : null}
                </div>
              )}
              {Object.keys(models).map((short, i) =>
                typeIt ? (
                  <FormField id={`${base}-model-${short}`} label={modelLabel(short)} key={short}>
                    <input
                      id={`${base}-model-${short}`}
                      ref={i === 0 ? firstField : undefined}
                      type="text"
                      value={models[short]}
                      autoComplete="off"
                      list={kind?.model_examples?.length ? examplesId : undefined}
                      onChange={(e) => setModels({ ...models, [short]: e.target.value })}
                    />
                  </FormField>
                ) : (
                  <ModelSelect
                    key={short}
                    id={`${base}-model-${short}`}
                    ref={i === 0 ? firstModel : undefined}
                    label={modelLabel(short)}
                    value={models[short]}
                    models={listedModels}
                    keep={currentModels}
                    disabled={listed.isPending}
                    pickLabel={t("welcome.ai.model_pick")}
                    onChange={(id) => setModels({ ...models, [short]: id })}
                  />
                ),
              )}
              {!(HARDER in account.models) &&
                (typeIt ? (
                  <FormField id={`${base}-model-new`} label={t("ai_accounts.model_add_harder")}>
                    <input
                      id={`${base}-model-new`}
                      type="text"
                      value={harder}
                      autoComplete="off"
                      list={kind?.model_examples?.length ? examplesId : undefined}
                      onChange={(e) => setHarder(e.target.value)}
                    />
                  </FormField>
                ) : (
                  <ModelSelect
                    id={`${base}-model-new`}
                    label={t("ai_accounts.model_add_harder")}
                    value={harder}
                    models={listedModels}
                    keep={currentModels}
                    disabled={listed.isPending}
                    pickLabel={t("welcome.ai.model_pick")}
                    sameLabel={t("welcome.ai.model_same")}
                    onChange={setHarder}
                  />
                ))}
              {offersHarderBackup && (
                <label className="check-line">
                  <input type="checkbox" checked={moveHarder} onChange={(e) => setMoveHarder(e.target.checked)} />
                  <span>{t("ai_accounts.harder_backup")}</span>
                </label>
              )}
              {kind?.model_examples?.length ? (
                <datalist id={examplesId}>
                  {kind.model_examples.map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>
              ) : null}
            </CheckboxGroup>
            <Actions align="end">
              <Button variant="quiet" disabled={busy} onClick={close}>
                {t("ai_accounts.cancel")}
              </Button>
              {offeredModels && (
                <Button disabled={busy} onClick={() => void changeModels(false)}>
                  {t("ai_accounts.switch_without_check")}
                </Button>
              )}
              <Button variant="primary" type="submit" disabled={busy || !modelsChanged || modelsBlank}>
                {busy ? t("ai_accounts.saving") : offeredModels ? checkLabel(modelsOffer.data) : t("ai_accounts.save")}
              </Button>
            </Actions>
          </form>
        )}
        {gate && (
          <div role="alert">
            <p className="hint">{gate.words}</p>
            <Actions align="end">
              <Button variant="quiet" onClick={() => setGate(null)}>
                {t("ai_accounts.cancel")}
              </Button>
              <Button
                variant="primary"
                onClick={() => {
                  const go = gate.run;
                  setGate(null);
                  go();
                }}
              >
                {t("ai_accounts.go_ahead")}
              </Button>
            </Actions>
          </div>
        )}
        {problem && (
          <p className="problem-note" role="alert">
            {problem}
          </p>
        )}
        <div role="status" aria-live="polite">
          {testing && <p className="hint">{t("ai_accounts.testing")}</p>}
          {result && (
            <p className={result.ok ? styles.ok : styles.bad}>
              {resultText}
              {" "}
              <Icon name={result.ok ? "check" : "close"} size={14} />
            </p>
          )}
          {result?.program_note && <p className="hint" data-program-note="">{result.program_note}</p>}
          {result && refusal === result && replaceOffer}
        </div>
      </div>
    </Row>
    {confirmingRemove && (
      <ModalPanel titleId={`${base}-remove`} onClose={() => setConfirmingRemove(false)}>
        <h2 id={`${base}-remove`}>{t("ai_accounts.remove_title", { name })}</h2>
        <p>{t(keyGoesAtOnce ? "ai_accounts.remove_text_no_undo" : "ai_accounts.remove_text")}</p>
        <DialogFooter>
          <Button variant="quiet" autoFocus onClick={() => setConfirmingRemove(false)}>
            {t("action.cancel")}
          </Button>
          <Button
            variant="primary"
            onClick={() => {
              setConfirmingRemove(false);
              doRemove();
            }}
          >
            {t(keyGoesAtOnce ? "ai_accounts.remove_go_key" : "ai_accounts.remove_go")}
          </Button>
        </DialogFooter>
      </ModalPanel>
    )}
    {signIn.dialog}
    </>
  );
}
