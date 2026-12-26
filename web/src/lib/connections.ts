// How each connection stands, told from its own state and its account's (design 7.9): a source is read only when it is on and
// the account it reads as is signed in, so a row that is not being read never says it was, whatever its last read said.
// One account that needs signing in is one thing to tell, however many sources it has.
import type { S } from "./api";

type Source = S["WatchSourceView"];

/** What an account's standing is told from, of one source: the source list gives it whole and the compact account-health read
 * gives just this, so Today and the header say the same thing whichever they read. */
export type AccountSource = Pick<Source, "id" | "label" | "connector" | "connector_label" | "enabled" | "account" | "account_state" | "read_at"> & {
  /** The name of the sign-in it reads through; absent when it signs in to nothing. */
  sign_in?: Source["sign_in"];
  reads?: Source["reads"];
  sides?: Source["sides"];
  last?: Pick<NonNullable<Source["last"]>, "outcome" | "error_kind"> | null;
};

/** Which account a source belongs to: the one it reads as, or, with no account, itself. Never its name: two calendars added by link can
 * have the same one. Everything that groups sources by account does it with this key. */
export const accountKey = (source: Pick<AccountSource, "id" | "account">): string => source.account || `source:${source.id}`;

/** Two names that read the same, told apart: the second is "<name> (2)". */
export type Numbered = (name: string, n: number) => string;

/** The names in order, each one that was said before with a number after it that no other of them has. */
export function toldApart(names: readonly string[], numbered: Numbered): string[] {
  const held = new Set(names);
  const said = new Set<string>();
  return names.map((name) => {
    let words = name;
    for (let n = 2; said.has(words) || (words !== name && held.has(words)); n += 1) words = numbered(name, n);
    said.add(words);
    return words;
  });
}

/** What each account is called, by its key: its address, or the name of the connection that has none. Told apart over every source given,
 * on or off, so the header and the cards call each the same. */
export function accountTitles(sources: readonly AccountSource[], numbered?: Numbered): Map<string, string> {
  const names = new Map<string, string>();
  for (const s of sources) if (!names.has(accountKey(s))) names.set(accountKey(s), s.account || s.label);
  const said = numbered ? toldApart([...names.values()], numbered) : [...names.values()];
  return new Map([...names.keys()].map((key, i) => [key, said[i]]));
}

/** What a source says about itself: off, read at its last try, not read yet, waiting (the service asked to wait),
 * offline, failed, or needing the person to sign in (its account is signed out, can't be renewed or was refused). */
export type SourceState = "off" | "read" | "never" | "waiting" | "offline" | "failed" | "sign_in";

/** Whether the person has to sign in for a source to be read, and why: the account was signed out (`signed_out`), or it
 * expired or was refused by the service (`again`). None for a source that needs nothing from the person. */
export function signInNeed(source: AccountSource): "signed_out" | "again" | null {
  if (!source.enabled) return null;
  if (source.account_state === "signed_out") return "signed_out";
  if (source.account_state === "expired") return "again";
  if (source.last?.outcome !== "failed") return null;
  // A refusal of a signed-in account is the same ask as an expired sign-in: the service no longer lets this account in.
  return source.last.error_kind === "auth" || (source.last.error_kind === "no_access" && !!source.account) ? "again" : null;
}

export function sourceState(source: AccountSource): SourceState {
  if (!source.enabled) return "off";
  if (signInNeed(source)) return "sign_in";
  switch (source.last?.outcome) {
    case undefined:
      return "never";
    case "failed":
      return "failed";
    case "offline":
      return "offline";
    case "throttled":
      return "waiting";
    default:
      return "read";
  }
}

/** The sign-in a source reads through: the one the app names for it, else its add-on's own, the one that holds its account where the
 * add-on offers several. Signing in again opens this one, never another service of the same add-on. */
export function signInOf<T extends Pick<S["SignInView"], "name" | "accounts">>(source: Pick<AccountSource, "connector" | "account" | "sign_in">, signIns: readonly T[] | undefined): T | undefined {
  const all = signIns ?? [];
  const named = source.sign_in ? all.find((s) => s.name === source.sign_in) : undefined;
  if (named) return named;
  const addon = source.connector.includes("/") ? source.connector.split("/", 1)[0] : null;
  const own = addon ? all.filter((s) => s.name.split("/", 1)[0] === addon) : [];
  const address = source.account?.toLowerCase();
  return own.find((s) => address && (s.accounts ?? []).some((a) => a.address?.toLowerCase() === address)) ?? own[0];
}

/** One account that has to sign in: the address (none for a source that signs in with no named account) and the sources it
 * holds, so the sign-in is told once and not once for each of them. */
export interface SignInGroup {
  account: string | null;
  need: "signed_out" | "again";
  sources: Source[];
}

/** The sources that need a sign-in, grouped by the account they read as, the accounts in the order their sources are
 * listed. Within one account an expired sign-in outranks a signed-out one (it is the one to act on). */
export function signInGroups(sources: Source[]): SignInGroup[] {
  const groups = new Map<string, SignInGroup>();
  for (const source of sources) {
    const need = signInNeed(source);
    if (!need) continue;
    const key = source.account ?? `connector:${source.connector}`;
    const held = groups.get(key);
    if (!held) groups.set(key, { account: source.account ?? null, need, sources: [source] });
    else {
      held.sources.push(source);
      if (need === "again") held.need = "again";
    }
  }
  return [...groups.values()];
}

/** How one account stands, told once for the whole account however many connections it holds (design 7.1, 7.9): the header's
 * status and the Connections screen both read this, so they never say different things. */
export interface AccountState<T extends AccountSource = Source> {
  /** `accountKey` of its connections. */
  key: string;
  /** The account's address, or the name of a connection that signs in with no named account. */
  name: string;
  /** The connector of its first connection (to find the sign-in that renews it). */
  connector: string;
  sources: T[];
  /** What the account needs of the person, if anything: to sign in (the person signed out, or the sign-in ran out or was refused). */
  need: "signed_out" | "again" | null;
  /** Otherwise how its connections fared at their latest try: read, not read yet, couldn't be read, or no network. */
  fare: "read" | "never" | "failed" | "offline";
  /** Whether one of its connections is waiting on the service (asked to wait): told in the status, and a line on Today only once it
   * has gone on as long as a failing read would. */
  waiting: boolean;
  /** The earliest time one of its connections that is not being read was last read, an ISO time, or null when none ever was. */
  since: string | null;
  /** The latest time one of its connections was read, an ISO time, or null. */
  latest: string | null;
  tone: "ok" | "warn" | "danger" | "neutral";
}

/** Every account that has a connection switched on, in the order its connections are listed. `numbered` tells two of the same name apart. */
export function accountStates<T extends AccountSource = Source>(sources: T[], numbered?: Numbered): AccountState<T>[] {
  const titles = accountTitles(sources, numbered);
  const held = new Map<string, T[]>();
  for (const source of sources) {
    if (!source.enabled) continue;
    const key = accountKey(source);
    held.set(key, [...(held.get(key) ?? []), source]);
  }
  return [...held.entries()].map(([key, mine]) => {
    const needs = mine.map(signInNeed);
    const need = needs.includes("again") ? "again" : needs.includes("signed_out") ? "signed_out" : null;
    const states = mine.map(sourceState);
    const fare = states.includes("failed") ? "failed" : states.includes("offline") ? "offline" : states.every((s) => s === "never") ? "never" : "read";
    const reads = mine.filter((s) => s.read_at).map((s) => s.read_at as string);
    const stopped = mine.filter((s) => signInNeed(s) || sourceState(s) === "failed" || sourceState(s) === "offline" || sourceState(s) === "waiting");
    const stoppedReads = stopped.flatMap((s) => (s.read_at ? [s.read_at] : []));
    const since = stopped.length > 0 && stoppedReads.length === stopped.length ? [...stoppedReads].sort()[0] : null;
    const tone = need === "again" || fare === "failed" ? "danger" : need === "signed_out" || fare === "offline" ? "warn" : fare === "never" ? "neutral" : "ok";
    return { key, name: titles.get(key) ?? key, connector: mine[0].connector, sources: mine, need, fare, waiting: states.includes("waiting"), since, latest: reads.length > 0 ? [...reads].sort().at(-1)! : null, tone };
  });
}

/** The accounts that need the person to sign in. */
export const accountsNeedingYou = <T extends AccountSource = Source>(all: AccountState<T>[]): AccountState<T>[] => all.filter((a) => a.need !== null);
