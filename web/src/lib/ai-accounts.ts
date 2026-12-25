// What an AI account's row says (design 7.16): its name, its role in words, what it covers, its state and the one next step.
// Plain functions over the account views, so every combination of main and backup accounts is tested without a screen.
import type { S } from "./api";

export type Account = S["AiAccountView"];
export type Kind = S["EndpointView"];
export type Role = "work" | "backup" | "none";
type T = (key: string, vars?: Record<string, string | number>) => string;

/** The tiers in the order a person meets them: everyday work first, then harder work, then anything else. */
const TIERS = ["routine", "deep"];
const byTier = (a: string, b: string) => {
  const rank = (t: string) => (TIERS.includes(t) ? TIERS.indexOf(t) : TIERS.length);
  return rank(a) - rank(b) || a.localeCompare(b);
};

/** A name that is only a web address's host, with or without a port ("127.0.0.1:9355", "localhost:8080", "10.0.0.5"): where an
 * account lives is never what it is called. */
const HOST_ONLY = /^(?:localhost|\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-f:]+\]|[a-z0-9-]+(?:\.[a-z0-9-]+)*:\d{1,5})(?::\d{1,5})?$/i;

export const isHostName = (name: string): boolean => HOST_ONLY.test(name.trim());

/** A name for an account made from the address the person typed: the service's own name and "account" when the address is
 * only a host and a port (a service on this computer or a private network), else the domain with no port. */
export function nameFromAddress(address: string, fallback: string): string {
  try {
    const host = new URL(address).hostname;
    return host && !isHostName(host) && host.includes(".") ? host : fallback;
  } catch {
    return fallback;
  }
}

/** The kind where the person types the address of a service of their own: its catalog name is a menu choice, not a name for an account. */
const OWN_SERVICE = "other";

/** What an account with no name of its own is called: the service's name and "account", or for the service the person typed an
 * address for, a plain name of its own. */
export function defaultName(kind: Kind | undefined, t: T): string {
  if (!kind) return t("ai_accounts.default_name_plain");
  return kind.id === OWN_SERVICE ? t("ai_accounts.default_name_own") : t("ai_accounts.default_name", { service: kind.name });
}

export function accountName(account: Account, kind: Kind | undefined, t: T): string {
  const own = (account.label ?? "").trim();
  if (own && !isHostName(own)) return own;
  return defaultName(kind, t);
}

/** Whether a kind is the one the person gives an address for (its name is a menu choice, so a row never says it). */
export const isOwnService = (kind: Kind | undefined): boolean => kind?.id === OWN_SERVICE;

/** How an account's kinds of work fall: both, everyday only, harder only, or something else. */
export function workShape(tiers: string[]): "both" | "routine" | "deep" | "other" {
  const set = new Set(tiers);
  const other = [...set].some((x) => !TIERS.includes(x));
  if (set.has("routine") && set.has("deep") && !other) return "both";
  if (set.has("routine") && !other && !set.has("deep")) return "routine";
  if (set.has("deep") && !other && !set.has("routine")) return "deep";
  return "other";
}

export const roleOf = (a: Account): Role => (a.used_for.length ? "work" : (a.backup_for ?? []).length ? "backup" : "none");

/** Something is wrong with the account: its key is gone, or its last check failed. */
export const broken = (a: Account): boolean => a.key_state === "missing" || (a.check_failed_for ?? []).length > 0;

/** The working account first, then backups, then the rest; a broken one goes last within its group. Otherwise the order is kept. */
export function orderAccounts(list: Account[]): Account[] {
  const rank = (a: Account) => ["work", "backup", "none"].indexOf(roleOf(a)) * 2 + (broken(a) ? 1 : 0);
  return list.map((a, i) => ({ a, i })).sort((x, y) => rank(x.a) - rank(y.a) || x.i - y.i).map((x) => x.a);
}

/** The kinds of work an account does (or backs up) as words: "everyday and harder work". */
export function workWords(tiers: string[], t: T): string {
  const set = new Set(tiers);
  const has = (tier: string) => set.has(tier);
  const other = [...set].some((x) => !TIERS.includes(x));
  if (has("routine") && has("deep") && !other) return t("ai_accounts.work.both");
  if (has("routine") && !other && !has("deep")) return t("ai_accounts.work.routine");
  if (has("deep") && !other && !has("routine")) return t("ai_accounts.work.deep");
  return t("ai_accounts.work.other");
}

export interface Shortfall {
  /** A kind of work someone does. */
  tier: string;
  /** The account set to take it over, which does not cover it. */
  account: Account;
  /** Why it does not cover that kind, in the order the server gave. */
  whys: string[];
}

export interface Summary {
  /** No account is set up at all. */
  empty: boolean;
  /** The distinct accounts that do some work, each with the tiers it does, in the order the work is met. */
  mains: { account: Account; tiers: string[] }[];
  /** The accounts that stand in for at least one kind of work they cover, in the order they are tried. */
  backups: Account[];
  /** Tiers someone does, where a different account is set to take over and does not cover the kind. */
  short: Shortfall[];
  /** Tiers that someone does and nobody is set to take over. */
  gaps: string[];
}

/** Who does the work and who stands in, for the line above the rows. `chains` is not needed: an account's own lists say it. */
export function summarize(accounts: Account[]): Summary {
  const tiers = [...new Set(accounts.flatMap((a) => a.used_for))].sort(byTier);
  const mains: Summary["mains"] = [];
  for (const tier of tiers) {
    const account = accounts.find((a) => a.used_for.includes(tier));
    if (!account) continue;
    const found = mains.find((m) => m.account.name === account.name);
    if (found) found.tiers.push(tier);
    else mains.push({ account, tiers: [tier] });
  }
  // Configured means a different account is set to take over. Covered means that account can see the work and do
  // what it asks. An empty limit list is covered; a missing one is too, so a list from before this field still reads.
  const limitsOf = (account: Account, tier: string) => (account.backup_limits ?? []).filter((limit) => limit.tier === tier).map((limit) => limit.why);
  const configured = (account: Account, tier: string) => {
    const main = accounts.find((other) => other.used_for.includes(tier));
    return !!main && main.name !== account.name && (account.backup_for ?? []).includes(tier);
  };
  const covers = (account: Account, tier: string) => configured(account, tier) && limitsOf(account, tier).length === 0;
  const backups = accounts.filter((account) => !account.used_for.length && (account.backup_for ?? []).some((tier) => covers(account, tier)));
  const short: Shortfall[] = [];
  const gaps: string[] = [];
  for (const tier of tiers) {
    if (accounts.some((account) => covers(account, tier))) continue;
    const set = accounts.find((account) => configured(account, tier));
    if (set) short.push({ tier, account: set, whys: limitsOf(set, tier) });
    else gaps.push(tier);
  }
  return { empty: accounts.length === 0, mains, backups, short, gaps };
}

/** How long ago, in the words the sheet gives: "just now", "12 minutes ago", "2 hours ago", "3 days ago". */
export function ago(iso: string, now: Date, t: T): string {
  const then = new Date(iso);
  const minutes = Math.max(0, Math.round((now.getTime() - then.getTime()) / 60_000));
  if (minutes < 1) return t("ai_accounts.ago.now");
  const form = (n: number) => (n === 1 ? "one" : "other");
  if (minutes < 60) return t(`ai_accounts.ago.min.${form(minutes)}`, { n: minutes });
  const hours = Math.round(minutes / 60);
  if (hours < 48) return t(`ai_accounts.ago.hours.${form(hours)}`, { n: hours });
  return t("ai_accounts.ago.days", { n: Math.round(hours / 24) });
}

export type StateKind =
  | "no_key"
  | "missing"
  | "failed"
  | "paused"
  | "ending"
  | "failing"
  | "needs_check"
  | "checked_since_failure"
  | "unconfirmed"
  | "ready"
  | "checked"
  | "untested";

/** The worst state of the account, which is the one its row shows, and which tiers it concerns. */
export function stateOf(account: Account, kind: Kind | undefined, allTiers: string[]): { kind: StateKind; tiers: string[] } {
  if (account.key_state === "missing") return { kind: "missing", tiers: [] };
  if (account.key_state === "none" && kind?.needs_key) return { kind: "no_key", tiers: [] };
  const failed = account.check_failed_for ?? [];
  if (failed.length) return { kind: "failed", tiers: [...failed].sort(byTier) };
  if (account.paused_until) return { kind: "paused", tiers: [] };
  if (account.key_ending) return { kind: "ending", tiers: [] };
  // The server's readiness decides the rest when it is there: a success long ago is history, a later failure or changed
  // settings outrank it, and a check never hides a failure that came after the last success.
  const readiness = account.readiness;
  switch (readiness?.state) {
    case "failing":
      return { kind: "failing", tiers: [...(readiness.failing_for ?? [])].sort(byTier) };
    case "needs_check":
      return { kind: "needs_check", tiers: [] };
    case "checked_since_failure":
      return { kind: "checked_since_failure", tiers: [] };
    case "unconfirmed":
      return { kind: "unconfirmed", tiers: [] };
    case "ready":
      if (readiness.recent && account.answered_at) return { kind: "ready", tiers: [] };
      break;
    case undefined:
      if (account.answered_at) return { kind: "ready", tiers: [] };
  }
  const checked = account.checked_for ?? [];
  if (checked.length) return { kind: "checked", tiers: allTiers.every((x) => checked.includes(x)) ? [] : [...checked].sort(byTier) };
  return { kind: "untested", tiers: [] };
}

/** The tiers that exist, as far as the accounts say: those somebody does or stands in for, checked or failed. */
export function knownTiers(accounts: Account[]): string[] {
  return [...new Set(accounts.flatMap((a) => [...a.used_for, ...(a.backup_for ?? [])]))].sort(byTier);
}

export type Next = "add_key" | "see_why" | null;

/** The one next step, by state: no key adds one and a failed check is looked at. Every other row has no button: an account
 * is tested the moment it is added, and the menu can test it again. */
export function nextStep(state: StateKind): { step: Next; primary: boolean } {
  switch (state) {
    case "no_key":
    case "missing":
      return { step: "add_key", primary: true };
    case "failed":
      return { step: "see_why", primary: true };
    default:
      // An account is tested when it is added, so a row never waits for a Test button; testing again is in its menu.
      return { step: null, primary: false };
  }
}

/** The one statement of an account's price, in words: a price with its unit, "Included" where the account establishes it, or
 *  "Price unknown". It comes from the account's own price sources, never from a check or a sign-in. Empty until known. */
export function accountPriceWords(price: S["AiAccountView"]["price"], t: (key: string, vars?: Record<string, string | number>) => string, money: (usd: number) => string): string {
  if (!price) return "";
  if (price.kind === "included") return t("ai_price.included");
  if (price.kind === "unknown") return t("ai_price.unknown");
  const [only] = price.uses ?? [];
  if (price.varies || !only) return t("ai_price.varies");
  return t("ai_price.priced", { read: money(only.input_per_million), write: money(only.output_per_million) });
}

/** Why an account is held when it isn't a usage limit (a refused key, a sign-in that ended, a key not found, a program
 * the service no longer lets run), in words: what happened and what to do. Every screen that shows the hold reads it
 * here, so the status line, Today and the account's row say the same. */
export function accountHeldWords(t: T, held: string, account: string): { held: string; todo: string } {
  return { held: t(`held.${held}`, { account }), todo: t(`held.${held}.todo`) };
}
