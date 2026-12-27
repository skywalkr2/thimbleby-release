// Live updates: the server's event stream says when anything changed, and only the queries that change affects refresh.
// No polling. The browser's own offline and online events count too, so a lost connection shows within moments.
import { useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, asBackground, EVENTS_PATH } from "./api";
import { toldByWindow } from "./external-links";
import TABLE from "./live-table.json";
import { leaveFetching } from "./ready";
import { readVersionOf } from "./read-version";
import { openLiveSource, type LiveSource } from "./shared-stream";

export type LiveState = "connecting" | "live" | "offline";

/** How long a lost stream is given to come back (the browser retries by itself) before the app says it is offline. */
export const RETRY_BEFORE_OFFLINE_MS = 3000;
/** The longest "connecting" lasts: with no hello by then the app says it is offline, so the state always ends. */
export const CONNECT_LIMIT_MS = 10000;
/** When the browser says the network is gone and the app is served from this computer, the server is asked once, and
 * once more after this long, before the app says offline: a server on this computer answers whatever the network does. */
export const PROBE_RETRY_MS = 1500;
/** How often a stream the browser gave up on is opened afresh while the app is not connected. */
export const REOPEN_MS = 1500;

/** Whether the app is served from this computer. The browser's own online state says nothing about a server on the same
 * computer, so for such an app only the stream itself decides (a Wi-Fi change must not look like a broken app). */
export function servedHere(hostname: string = typeof location === "undefined" ? "" : location.hostname): boolean {
  const name = hostname.replace(/^\[|\]$/g, "").toLowerCase();
  return name === "localhost" || name.endsWith(".localhost") || name === "::1" || /^127(\.\d{1,3}){3}$/.test(name);
}

// A family is the first part of a query's key ("people"), or its first two parts ("today/queue") when only that one of the family
// shows the kind.
//
// `live-table.json` says, for each family, the kinds of record its answer is made from (`reads`; "add-on" is every kind an add-on
// brings). It is held against the code by `tests/test_live_table.py`: the test finds each family's address, watches which kinds the
// server reads to answer it, and refuses a family that misses one. A family it names nothing for reads again after every change,
// which is always safe: that is where a new screen starts, and where one that shows any kind of record (a record's own page) stays.
// `reads_its_own_kind` is for queries that name a record: ["record", "action", id] reads again when an action is written.
// Nearly every press writes a request, a change and a signal. Where only a few of those reach a screen, the server names the screen
// beside the kinds (`change_news` in `api/routes.py`) and the table leaves the kind out; the test keeps each with its reason.
const ADD_ON = "add-on";
const OWN_KIND: readonly string[] = TABLE.reads_its_own_kind;

/** The query families each kind of record affects. A kind only ever read by screens that always read again names none. */
const AFFECTS: ReadonlyMap<string, string[]> = (() => {
  const found = new Map<string, string[]>(TABLE.named_by_no_screen.map((kind) => [kind, []]));
  for (const [family, kinds] of Object.entries(TABLE.reads)) {
    for (const kind of kinds) found.set(kind, [...(found.get(kind) ?? []), family]);
  }
  return found;
})();

/** Whether a query belongs to one of the families: by the first part of its key, or by its first two ("today/queue"). */
export function inFamilies(key: readonly unknown[], wanted: ReadonlySet<string>): boolean {
  const first = String(key[0]);
  return wanted.has(first) || (key.length > 1 && wanted.has(`${first}/${String(key[1])}`));
}

/** Every family the table says something of. */
const MAPPED: ReadonlySet<string> = new Set([...Object.keys(TABLE.reads), ...OWN_KIND]);

/** Whether the table says nothing of this query's family, so a write can't say whether it changed what the query shows. */
export function unmapped(key: readonly unknown[]): boolean {
  return !inFamilies(key, MAPPED);
}

/** Whether a query reads again after a change to these families: one of them, or a query the table says nothing of, which
 * reads again after every change rather than staying stale. */
export function readsAgain(key: readonly unknown[], wanted: ReadonlySet<string>): boolean {
  return inFamilies(key, wanted) || unmapped(key);
}

/** The query keys' first parts to refresh for the kinds of record written, or null to refresh everything: an empty list
 * means something other than a record changed (a setting, a source's state), and a kind this table doesn't know is not
 * guessed at. An add-on's own kind (it has a slash) refreshes the screens that show add-ons' records. */
export function familiesFor(kinds: readonly string[]): string[] | null {
  if (!kinds.length) return null;
  const families = new Set<string>();
  for (const kind of kinds) {
    const known = AFFECTS.get(kind.includes("/") ? ADD_ON : kind);
    if (!known) return null;
    for (const family of [...known, ...OWN_KIND.map((own) => `${own}/${kind}`)]) families.add(family);
  }
  return [...families];
}

/** The ledger position a "changed" event's data says it announces up to, or null when it names none. */
export function positionOf(data: string): number | null {
  try {
    const parsed: unknown = JSON.parse(data);
    if (parsed && typeof parsed === "object" && "position" in parsed && typeof parsed.position === "number") return parsed.position;
  } catch {
    // A bare number, or anything else, names no position.
  }
  return null;
}

/** What a "changed" event's data says: the kinds written, or null when it names none (an older server sends a number). */
export function kindsOf(data: string): string[] | null {
  try {
    const parsed: unknown = JSON.parse(data);
    if (parsed && typeof parsed === "object" && "kinds" in parsed && Array.isArray(parsed.kinds)) {
      return parsed.kinds.filter((k): k is string => typeof k === "string");
    }
  } catch {
    // A bare number, or anything else, means everything may have changed.
  }
  return null;
}

/** The query families a "changed" event names besides its kinds (a change that wrote no record, such as a step of setup), or
 * null when it names none. */
export function familiesOf(data: string): string[] | null {
  try {
    const parsed: unknown = JSON.parse(data);
    if (parsed && typeof parsed === "object" && "families" in parsed && Array.isArray(parsed.families)) {
      return parsed.families.filter((f): f is string => typeof f === "string");
    }
  } catch {
    // A bare number, or anything else, names no families.
  }
  return null;
}

/** How long after the person's own write the stream's echo of it is not read again for a screen the write is still reading. */
export const OWN_WRITE_WINDOW_MS = 1500;
interface OwnRefresh {
  at: number;
  kinds: ReadonlySet<string>;
  /** Where the ledger stood when the server answered the write, or null when it did not say. */
  position: number | null;
  /** The query families the write reads again, or null when it reads everything. */
  families: ReadonlySet<string> | null;
}
const ownRefreshes = new WeakMap<QueryClient, OwnRefresh>();

/** Records that a write of this app just answered and is about to read its screens again. */
export function noteOwnRefresh(client: QueryClient, kinds: readonly string[], now: number = Date.now(), position: number | null = null, families: readonly string[] | null = familiesFor(kinds)): void {
  ownRefreshes.set(client, { at: now, kinds: new Set(kinds), position, families: families ? new Set(families) : null });
}

// The stream may tell of a write before the write's own answer reaches the page. An event that comes while a write of this app is
// out is held until the write answers (or the window passes), so it can be told from another writer's change.
const writesOut = new WeakMap<QueryClient, { count: number; held: { data: string; timer: ReturnType<typeof setTimeout> }[] }>();

/** A write of this app has been sent and has not answered. */
export function writeSent(client: QueryClient): void {
  const out = writesOut.get(client) ?? { count: 0, held: [] };
  out.count += 1;
  writesOut.set(client, out);
}

/** The write answered (or failed), and its own refresh was noted: the events held meanwhile are told apart from it now. */
export function writeAnswered(client: QueryClient): void {
  const out = writesOut.get(client);
  if (!out) return;
  out.count = Math.max(0, out.count - 1);
  if (out.count > 0) return;
  const held = out.held.splice(0);
  for (const h of held) {
    clearTimeout(h.timer);
    void applyEvent(client, h.data);
  }
}

/** Refreshes the queries an event's data says it affects, or all of them when it doesn't say. An event that only repeats
 * what the person's own write just wrote is not read again: the write's own reads came after its answer. */
export function invalidateFor(client: QueryClient, data: string): void {
  void invalidateWith(client, data);
}

/** `invalidateFor`, giving back when the reads it started have answered, and sharing the queries read already by `done`. */
function invalidateWith(client: QueryClient, data: string, done?: Set<Query>): Promise<void> {
  const out = writesOut.get(client);
  if (out && out.count > 0) {
    const entry = { data, timer: setTimeout(() => {
      const at = out.held.indexOf(entry);
      if (at >= 0) out.held.splice(at, 1);
      void applyEvent(client, data);
    }, OWN_WRITE_WINDOW_MS) };
    out.held.push(entry);
    return Promise.resolve();
  }
  return applyEvent(client, data, done);
}

/** The queries whose lines the person is looking at and answering: read before the rest, because the server answers the reads
 * of a busy moment more or less together, and a line that has been dealt with must not wait behind every other screen's read.
 * Today's lines, unless the screen on display names its own (`useReadsFirst`): the menu's count keeps Today's queue read on every
 * screen, and a row the person just added to another screen's list must not wait behind it. */
const READ_FIRST: ReadonlySet<string> = new Set(["today/queue"]);
/** The families each screen on display has named, the last one shown last. */
const shownFirst: Array<ReadonlySet<string>> = [];

/** Names the families the screen on display draws its rows from, read first after any change for as long as it is shown. */
export function useReadsFirst(families: readonly string[]): void {
  const named = families.join("\n");
  useEffect(() => {
    const set: ReadonlySet<string> = new Set(named.split("\n"));
    shownFirst.push(set);
    return () => {
      const at = shownFirst.lastIndexOf(set);
      if (at >= 0) shownFirst.splice(at, 1);
    };
  }, [named]);
}
/** How long the rest waits for the first reads before it starts anyway, so a slow first read never holds the others back for long. */
export const READ_FIRST_HEAD_START_MS = 1500;

/** The one repeat owed for a query whose read is out, shared by every round that asks while that same read is out (`after`, the read's
 * own promise); cleared when it starts. A round that asks once another read has replaced it owes a repeat of its own, after the new read,
 * which may have begun before the round's news. */
const owedRepeats = new WeakMap<Query, { after: Promise<unknown> | undefined; repeat: Promise<unknown> }>();

/** Keeps the mark "read again" on a query whose read is out when it is marked. That read began before the news, and its answer would
 * take the mark off: what it brings is shown, and the query stays marked. One the round leaves alone, as nobody was looking at it, is
 * read again as soon as that read ends when it has come on screen meanwhile, because a screen that opened during the read joined it. */
function keepMarked(client: QueryClient, query: Query, readAgain?: () => void): void {
  if (query.state.fetchStatus !== "fetching" || !query.promise) return;
  const mark = () => void client.invalidateQueries({ predicate: (one) => one === query, refetchType: "none" });
  void query.promise.then(() => {
    mark();
    if (query.isActive()) readAgain?.();
  }, mark);
}

/** Marks every query the predicate names as out of date, then reads the ones on screen: the lines first, the others once those have
 * answered (or after a short head start). With `joinOut`, a read already out is not cancelled: its answer is used the moment it
 * comes (a cancelled read's answer is thrown away, and under load each cancel started a read that took as long again), and the
 * query is read once more after it, so news the read began too early to see is not lost. Without it, a read out is replaced, as a
 * read that began before the person's own write has nothing of it; a query's first read can't be replaced, so it is read once more
 * after it too. A read that began before the mark never takes the mark off (`keepMarked`). */
export function readInOrder(client: QueryClient, wanted: (query: Query) => boolean, joinOut = false, started?: () => void, background = false): Promise<void> {
  void client.invalidateQueries({ predicate: wanted, refetchType: "none" });
  const active = client.getQueryCache().findAll({ predicate: wanted, type: "active" });
  const firstFamilies = shownFirst.at(-1) ?? READ_FIRST;
  const first = active.filter((query) => inFamilies(query.queryKey, firstFamilies));
  const rest = active.filter((query) => !first.includes(query));
  // With `background`, each read is started inside the background scope (`asBackground`), including the second one after a read joined.
  const fetchOne = (one: Query, options?: { cancelRefetch: boolean }) => {
    const start = () => client.refetchQueries({ predicate: (query) => query === one }, options);
    return background ? asBackground(start) : start();
  };
  for (const query of client.getQueryCache().findAll({ predicate: wanted, fetchStatus: "fetching" })) {
    const later = () => {
      void fetchOne(query, { cancelRefetch: false });
      started?.();
    };
    keepMarked(client, query, active.includes(query) ? undefined : later);
  }
  const readOne = (one: Query): Promise<unknown> => {
    if (one.state.fetchStatus !== "fetching" || !(joinOut || one.state.data === undefined)) return fetchOne(one);
    // A repeat already owed for this query is shared by every round that asks while the same read is out.
    const out = one.promise;
    const owedAlready = owedRepeats.get(one);
    if (owedAlready && owedAlready.after === out) return owedAlready.repeat;
    const repeat: Promise<unknown> = fetchOne(one, { cancelRefetch: false })
      .catch(() => undefined)
      .then(() => {
        // The repeat starts now: the debt is paid, and a round that asks from here owes the next one.
        if (owedRepeats.get(one)?.repeat === repeat) owedRepeats.delete(one);
        return fetchOne(one, { cancelRefetch: false });
      });
    owedRepeats.set(one, { after: out, repeat });
    return repeat;
  };
  // `started` is called each time a group's reads have been sent, for a caller that marks the reads under way.
  const readAll = (queries: Query[]) => {
    const done = Promise.all(queries.map(readOne)).then(() => undefined);
    started?.();
    return done;
  };
  if (!first.length) return readAll(rest);
  const firstDone = readAll(first);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const headStart = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, READ_FIRST_HEAD_START_MS);
  });
  const restDone = Promise.race([firstDone, headStart]).then(() => {
    clearTimeout(timer);
    return readAll(rest);
  });
  return Promise.all([firstDone, restDone]).then(() => undefined);
}

/** An event that only repeats the kinds the person's own write just wrote leaves alone a query that is reading right now (the
 * write's own refresh), so a write is not read twice at once. A query already refreshed is read again: the assistant may have
 * written the same kind meanwhile, and a read that started before that would otherwise stay on screen. A read that returns the
 * same data redraws nothing. Any other kind always reads.
 *
 * The one exception is exact: the server says where the ledger stood when it answered the write, and where an event's news
 * ends. An event that ends no later announces nothing the write's reads (made after its answer) missed, so a query the write
 * read again is not repeated, even when its read has finished; only the screens the server named beside the kinds are left to
 * read. That holds however late the news of records comes: it may have waited behind another round of reads. Anything past that position is another writer's change and reads. */
function applyEvent(client: QueryClient, data: string, done?: Set<Query>): Promise<void> {
  const kinds = kindsOf(data) ?? [];
  const named = familiesOf(data);
  // Kinds that name nothing, with families the change itself named, read only those; kinds and families read both.
  const families = kinds.length ? (familiesFor(kinds) && named ? [...familiesFor(kinds)!, ...named] : familiesFor(kinds)) : (named ?? familiesFor(kinds));
  const wanted = families ? new Set(families) : null;
  const own = ownRefreshes.get(client);
  const position = positionOf(data);
  // News of a change past the place the person's own write was answered at is someone else's (the worker's, after Go),
  // never that write's echo, even when it is of the same kinds.
  const later = own !== undefined && own.position !== null && position !== null && position > own.position;
  const echo =
    own !== undefined && !later && kinds.length > 0 && Date.now() - own.at < OWN_WRITE_WINDOW_MS && kinds.every((k) => own.kinds.has(k));
  // Only news of records is placed by the ledger; a change outside it (a setting, a step of setup) moves no position, so of that
  // only what comes at once is the write's own.
  const recent = own !== undefined && Date.now() - own.at < OWN_WRITE_WINDOW_MS;
  const told = own !== undefined && own.position !== null && position !== null && position <= own.position && (recent || kinds.length > 0);
  const beside: ReadonlySet<string> = new Set(recent ? [] : named);
  // Of such news only what the write did not read again is left: the screens the server named beside the kinds. A read of the
  // write's that failed is not taken for one that answered.
  const covered = (query: Query) =>
    told &&
    query.state.status !== "error" &&
    !inFamilies(query.queryKey, beside) &&
    (own.families === null || (wanted !== null && readsAgain(query.queryKey, own.families)));
  const matching = client
    .getQueryCache()
    .findAll({
      predicate: (query) => {
        if (wanted && !readsAgain(query.queryKey, wanted)) return false;
        if (covered(query)) return false;
        if (echo && query.state.fetchStatus === "fetching") return false;
        return true;
      },
    })
    // A query already read again for an earlier event of the same burst is not read a second time.
    .filter((query) => !done?.has(query));
  for (const query of matching) done?.add(query);
  // A read already out is not cancelled by news that arrives after it started (see `readInOrder`).
  // A change this page did not make: its reads are not what the ready mark waits for. The page's own write just before it (the echo)
  // is read by that write, which counts.
  const reads = readInOrder(client, (query) => matching.includes(query), true, echo ? undefined : () => leaveFetching(client), true);
  return reads;
}

/** The shortest time a burst of events is held while its first read goes out, so events that follow close behind join it. */
export const BURST_HOLD_MS = 200;
/** The longest a read can hold the events behind it: a read that hangs never freezes the screen. */
export const BURST_LIMIT_MS = 5000;
/** The shortest time between two rounds of reads started by the stream's events. Every read the page makes restarts the
 * worker's quiet window, so a page that read again for each finished item kept the worker paused and slowed its own backlog;
 * events inside this window wait and read together when it ends. The person's own writes are not held (they read at once). */
export const BACKGROUND_READ_WINDOW_MS = 4000;
interface Burst {
  /** Whether a read for an earlier event is out and later events wait for it. */
  busy: boolean;
  held: string[];
  /** When the last round of reads for events began, and the timer that ends the window the held events wait for. */
  lastStart: number;
  timer?: ReturnType<typeof setTimeout>;
}
const bursts = new WeakMap<QueryClient, Burst>();
/** Callers waiting for the event reads to end (`readsAnswered`), told each time a round of them finishes. */
const burstWatchers = new WeakMap<QueryClient, Set<() => void>>();

function tellWatchers(client: QueryClient): void {
  for (const watcher of [...(burstWatchers.get(client) ?? [])]) watcher();
}

/** Whether reads for the stream's events are out or waiting their turn. */
function burstBusy(client: QueryClient): boolean {
  const burst = bursts.get(client);
  return !!burst && (burst.busy || burst.timer !== undefined || burst.held.length > 0);
}

/** Whether a read the screen shows failed and has not answered well since: it is on screen (something watches it), and its last read ended in an error.
 * An answer that there is no such thing is an answer, not a failed read. */
export function readsFailed(client: QueryClient): boolean {
  return client.getQueryCache().findAll({ type: "active" }).some((query) => query.state.status === "error" && query.state.fetchStatus === "idle" && !(query.state.error instanceof ApiError && query.state.error.status === 404));
}

/** Resolves, with whether any read failed, when no read is out and no event's reads wait: the moment the data on screen has
 * arrived. It looks again after every change in the query cache and every finished round of event reads. */
export function readsAnswered(client: QueryClient): Promise<boolean> {
  return new Promise((resolve) => {
    const watchers = burstWatchers.get(client) ?? new Set<() => void>();
    burstWatchers.set(client, watchers);
    let done = false;
    const check = () => {
      if (done || client.isFetching() > 0 || burstBusy(client)) return;
      done = true;
      unsubscribe();
      watchers.delete(check);
      resolve(readsFailed(client));
    };
    const unsubscribe = client.getQueryCache().subscribe(check);
    watchers.add(check);
    // Reads the caller just started are out by the next turn.
    void Promise.resolve().then(check);
  });
}

/** Reads again what a stream event affects. The first event of a quiet moment reads at once. Events that arrive while
 * its reads are out wait, and then read together: each query they name is read once for all of them, after the last,
 * so a burst of the assistant's events (a first read of many messages) is a handful of reads and never one per event. */
export function queueEvent(client: QueryClient, data: string): void {
  const burst = bursts.get(client) ?? { busy: false, held: [], lastStart: Number.NEGATIVE_INFINITY };
  bursts.set(client, burst);
  if (burst.busy || burst.timer !== undefined) {
    burst.held.push(data);
    return;
  }
  const wait = burst.lastStart + BACKGROUND_READ_WINDOW_MS - Date.now();
  if (wait > 0) {
    burst.held.push(data);
    burst.timer = setTimeout(() => {
      burst.timer = undefined;
      const events = burst.held.splice(0);
      if (events.length) run(events);
      else tellWatchers(client);
    }, wait);
    return;
  }
  run([data]);
  function run(events: string[]) {
    burst.busy = true;
    burst.lastStart = Date.now();
    const seen = new Set<Query>();
    const settled: Promise<unknown>[] = [];
    for (const one of events) settled.push(invalidateWith(client, one, seen));
    let ended = false;
    const next = () => {
      if (ended) return;
      ended = true;
      burst.busy = false;
      const wait = burst.lastStart + BACKGROUND_READ_WINDOW_MS - Date.now();
      if (!burst.held.length || burst.timer !== undefined) {
        tellWatchers(client);
        return;
      }
      burst.timer = setTimeout(() => {
        burst.timer = undefined;
        const more = burst.held.splice(0);
        if (more.length) run(more);
        else tellWatchers(client);
      }, Math.max(0, wait));
    };
    const hold = new Promise<void>((resolve) => setTimeout(resolve, BURST_HOLD_MS));
    const limit = setTimeout(next, BURST_LIMIT_MS);
    void Promise.all([hold, Promise.allSettled(settled)]).then(() => {
      clearTimeout(limit);
      next();
    });
  }
}

/** What the stream's first hello asks again: a query whose data was read at the version the hello carries or later is up to
 * date and stays; one still being read is judged by its answer; any other is marked out of date and read again if on screen.
 * A hello that carries no version (an older server) asks everything again, as a reconnect does. */
export function catchUp(client: QueryClient, data: string): void {
  const version = typeof data === "string" && data.trim() !== "" ? Number(data) : Number.NaN;
  if (!Number.isFinite(version)) {
    void client.invalidateQueries();
    return;
  }
  const cache = client.getQueryCache();
  const upToDate = (query: Query) => (readVersionOf(query.state.data) ?? -1) >= version;
  const stale = (query: Query) => {
    if (!upToDate(query)) void client.invalidateQueries({ predicate: (one) => one === query });
  };
  for (const query of cache.getAll()) {
    if (query.state.fetchStatus !== "fetching") {
      stale(query);
      continue;
    }
    // A read under way began before this hello was seen: its own answer says whether it began early enough.
    const unsubscribe = cache.subscribe((event) => {
      if (event.query !== query || query.state.fetchStatus === "fetching") return;
      unsubscribe();
      stale(query);
    });
  }
}

/** `hellos` counts how many times the stream has (re)connected, so a caller can wait for the next one. */
export function useLive(): { state: LiveState; lastUpdate: Date | null; hellos: number; refresh: () => void; reconnect: () => void; refreshing: boolean; failed: boolean } {
  const client = useQueryClient();
  const [state, setState] = useState<LiveState>(() => (typeof navigator !== "undefined" && navigator.onLine === false && !servedHere() ? "offline" : "connecting"));
  // When the data on screen last arrived: set once the reads an event or a refresh started have answered, never at the click or the event.
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);
  /** The person's own Refresh is out. */
  const [refreshing, setRefreshing] = useState(false);
  /** The last refresh left a read failed: the old time stays. */
  const [failed, setFailed] = useState(false);
  /** Whether a wait for the reads to answer is out: one at a time, since it ends only when every read has answered. */
  const waiting = useRef(false);
  const refreshingNow = useRef(false);
  const gone = useRef(false);
  const [hellos, setHellos] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const source = useRef<LiveSource | null>(null);
  /** Set when a stream that was working fails: the next "connecting" is a retry, with the shorter time. */
  const lost = useRef(false);
  /** Whether the stream has said hello since this page opened. */
  const hadHello = useRef(false);

  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
    };
  }, []);

  /** Notes the time the data arrived once every read has answered; a failed read is said and the old time kept. */
  const arrived = useCallback(() => {
    // A wait already out ends only when these reads have answered too, so many events during a busy stretch share one.
    if (waiting.current) return;
    waiting.current = true;
    void readsAnswered(client).then((bad) => {
      waiting.current = false;
      if (gone.current) return;
      setFailed(bad);
      if (!bad) setLastUpdate(new Date());
      setRefreshing(false);
      refreshingNow.current = false;
    });
  }, [client]);

  useEffect(() => {
    if (typeof fetch === "undefined") return;
    const stream = openLiveSource(EVENTS_PATH);
    source.current = stream;
    stream.addEventListener("hello", (event) => {
      lost.current = false;
      // Only the page's first hello may trust the versions its reads carry: after a reconnect the server may have restarted.
      const first = !hadHello.current;
      hadHello.current = true;
      setState("live");
      setHellos((n) => n + 1);
      // A hello's reads count as the person's: the first comes while the first screen loads, a later one after a reconnect,
      // often as the person comes back; only the reads that `changed` events start are the page's own background refresh.
      if (first) catchUp(client, event.data);
      else void client.invalidateQueries();
      leaveFetching(client);
      arrived();
    });
    stream.addEventListener("changed", (event) => {
      queueEvent(client, event.data);
      arrived();
    });
    stream.addEventListener("window", (event) => toldByWindow(event.data));
    // A lost stream is retried before the state changes: the browser reconnects by itself, and the timer below ends
    // "connecting" in the offline line when nothing comes back.
    stream.onerror = () => {
      lost.current = true;
      setState((cur) => (cur === "live" ? "connecting" : cur));
    };
    return () => stream.close();
  }, [client, attempt, arrived]);

  // "Connecting" always ends: in live (the hello) or, after the limit, in offline. A lost stream gets the shorter retry time.
  useEffect(() => {
    if (state !== "connecting") return;
    const limit = lost.current ? RETRY_BEFORE_OFFLINE_MS : CONNECT_LIMIT_MS;
    lost.current = false;
    const timer = setTimeout(() => setState("offline"), limit);
    return () => clearTimeout(timer);
  }, [state]);

  // While not connected, a stream the browser gave up on (closed) is opened afresh, so coming back needs no click.
  useEffect(() => {
    if (state === "live") return;
    const timer = setInterval(() => {
      if (source.current?.readyState === 2) setAttempt((n) => n + 1);
    }, REOPEN_MS);
    return () => clearInterval(timer);
  }, [state]);

  useEffect(() => {
    let gone = false;
    const reachable = async () => {
      try {
        await fetch("api/status", { cache: "no-store", credentials: "same-origin" });
        return true; // any answer, an error status included, means the server is there
      } catch {
        return false;
      }
    };
    const goOffline = () => {
      if (!servedHere()) {
        setState("offline");
        return;
      }
      void (async () => {
        if (await reachable()) return;
        await new Promise((resolve) => setTimeout(resolve, PROBE_RETRY_MS));
        if (!gone && !(await reachable())) setState("offline");
      })();
    };
    const goOnline = () => {
      setState("connecting");
      // A stream the server closed does not retry by itself; a fresh one is opened.
      if (source.current?.readyState === 2) setAttempt((n) => n + 1);
    };
    window.addEventListener("offline", goOffline);
    window.addEventListener("online", goOnline);
    // The connection may already have been lost before this ran.
    if (navigator.onLine === false) goOffline();
    return () => {
      gone = true;
      window.removeEventListener("offline", goOffline);
      window.removeEventListener("online", goOnline);
    };
  }, []);

  const refresh = useCallback(() => {
    // Shown at once; a second press while it runs does nothing.
    if (refreshingNow.current) return;
    refreshingNow.current = true;
    setRefreshing(true);
    void client.invalidateQueries();
    arrived();
  }, [client, arrived]);

  /** Opens the event stream afresh, for "Try now" while the connection is down. */
  const reconnect = useCallback(() => {
    setState((cur) => (cur === "offline" && typeof navigator !== "undefined" && navigator.onLine === false && !servedHere() ? cur : "connecting"));
    setAttempt((n) => n + 1);
  }, []);

  return { state, lastUpdate, hellos, refresh, reconnect, refreshing, failed };
}
