// What a read of older mail says when the service slowed it down or failed partway: what was kept and when the rest
// continues, in the person's own time and plain words (never the service's text).
import { clockTime, shortWaitMinutes, wallWhen } from "./dates";

type Say = (key: string, vars?: Record<string, string | number>) => string;

/** When a wait ends, in words: a wait of about a minute or less "in a minute or so", one shorter than `ui.short_wait_minutes` "in a few
 * minutes", and a longer one "around" the time of day. Every place that says when a read carries on says it through this. */
export function waitWhen(until: string, t: Say): string {
  const minutes = minutesUntil(until);
  if (minutes <= 1.5) return t("read.wait.minute");
  if (minutes < shortWaitMinutes()) return t("read.wait.few");
  return t("read.wait.around", { time: clockTime(until) });
}

/** Minutes from now to a moment the server wrote; a moment that can't be read counts as a long wait, so a time of day is shown. */
function minutesUntil(until: string): number {
  const minutes = (new Date(until).getTime() - Date.now()) / 60000;
  return Number.isFinite(minutes) ? minutes : Infinity;
}

/** Whether a wait is short enough to say in words (`ui.short_wait_minutes`). */
export const isShortWait = (until: string): boolean => minutesUntil(until) < shortWaitMinutes();

/** What stopped a read, as the server states it: the kind of stop, when the rest continues by itself, and whether it gave
 * up and waits for the person. */
export type Stop = { stopped?: string | null; continues_at?: string | null; gave_up?: boolean; taken?: number | null; about?: number | null };

/** One sentence for a stop: when the rest continues, that it waits for the person, or what to do about a stop the person
 * has to deal with. Empty when the read did not stop. */
export function stopWords(stop: Stop, t: Say): string {
  if (!stop.stopped) return "";
  if (stop.gave_up) return t("read.stopped.gave_up");
  // Answered ahead of the account's first read: the older mail follows that read.
  if (stop.stopped === "first_look") return t("read.first_look.then_older");
  // Waiting for the worker's lane, or between its slices: nothing failed, so there is no time to give.
  if (stop.stopped === "queued" || stop.stopped === "reading") {
    // With how many there will be about, and some already in, the line counts: "400 of about 1,700".
    if (stop.about && stop.taken) return t("read.stopped.of", { taken: stop.taken, about: stop.about });
    return t(`read.stopped.${stop.stopped}`);
  }
  // A page that couldn't be worked through here: nothing of the service's, and it is tried again by itself.
  if (stop.stopped === "failed") return holdWords("retry", stop.continues_at, t);
  if (stop.continues_at && ["throttled", "outage", "offline"].includes(stop.stopped)) {
    // Nothing taken yet: the read starts then, rather than "the rest" continuing.
    const key = stop.taken === 0 ? `read.stopped.${stop.stopped}.start` : `read.stopped.${stop.stopped}`;
    return t(key, { when: waitWhen(stop.continues_at, t) });
  }
  return t(["auth", "no_access"].includes(stop.stopped) ? `read.stopped.${stop.stopped}` : "read.stopped.other");
}

/** Why reading is held, as the snapshot states it: a hold's reason, or for a wait on the service the kind of stop. */
const SERVICE_STOPS = ["throttled", "outage", "offline", "check_throttled", "check_offline"];

/** The one sentence for a hold, said the same by the account card, Today's notice, setup and the header: why, and when
 * it carries on when that is known. `carry_on` without its kind of stop (an older answer) says it waits for the service. */
export function holdWords(why: string, until: string | null | undefined, t: Say): string {
  if (why === "gave_up") return t("read.stopped.gave_up");
  const when = until ? waitWhen(until, t) : "";
  if (SERVICE_STOPS.includes(why)) return when ? t(`read.hold.${why}`, { when }) : t(`read.hold.${why}.untimed`);
  const known = ["choice", "go", "limit", "pause", "retry", "restart", "blocked", "carry_on"].includes(why) ? why : "blocked";
  return [t(`read.hold.${known}`), when ? t("read.hold.until", { when }) : ""].filter(Boolean).join(" ");
}

/** The waits the app resumes by itself: a wait on the service, a retry, and a read that carries on by itself. These say "It tries
 * again by itself" and never offer an action. */
const AUTOMATIC_HOLDS = [...SERVICE_STOPS, "retry", "carry_on"];

/** What the person can do about a hold. */
export type HoldActionKind = "go" | "limit" | "pause" | "restart" | "blocked";

/** The one action a hold offers, or null when nothing is asked of the person: a wait the app resumes by itself, and a read that
 * gave up (Today's own line for it carries the read on). A reason nobody knows says it needs a look, as `holdWords` does. */
export function holdActionKind(why: string | null | undefined): HoldActionKind | null {
  if (!why || why === "gave_up" || why === "choice" || AUTOMATIC_HOLDS.includes(why)) return null;
  return (["go", "limit", "pause", "restart"].includes(why) ? why : "blocked") as HoldActionKind;
}

/** One source's reading, as the account card, the Mail step and the snapshot give it. */
export type SourceReading = {
  phase: string;
  why?: string | null;
  until?: string | null;
  item?: string | null;
  taken?: number;
  about?: number | null;
  window?: string;
};

/** The words for one source's phase: the one place a phase becomes a sentence. `besideHeld` is whether another source of
 * the same account is held, so a source waiting its turn says it follows. Empty when there is nothing to say (complete,
 * or authorized and not read yet, which the first-read lines say). */
export function phaseWords(label: string, r: SourceReading, t: Say, tn: (key: string, n: number, vars?: Record<string, string | number>) => string, besideHeld = false): string {
  const taken = r.taken ?? 0;
  switch (r.phase) {
    case "held": {
      const head = taken > 0 ? tn("coverage.look_back.done", taken, { source: label }) : "";
      return [head, holdWords(r.why ?? "blocked", r.until, t)].filter(Boolean).join(" ");
    }
    case "queued":
      return besideHeld ? t("read.queued.beside", { source: label }) : t("read.stopped.queued");
    case "discovering":
    case "reading":
      // A new message being worked on is reading too, and none of it is older mail (S-3122).
      if (r.window && r.window !== "partial") return "";
      if (r.about && taken) return t("read.stopped.of", { taken, about: r.about });
      return t("read.stopped.reading");
    case "partial":
      // Older mail is missing only where some was asked for. A calendar whose check failed, or an inbox with all of its older
      // mail in, is told by its own state instead.
      return r.window && r.window !== "partial" ? "" : t("read.partial", { source: label });
    default:
      return "";
  }
}

/** Every source's reading in one, as the snapshot gives it to the header and setup. */
export type Standing = {
  phase: string;
  held?: { source: string; label: string; why: string; until?: string | null; item?: string | null }[];
  queued?: string[];
  partial?: string[];
  behind?: string[];
  last_read_at?: string | null;
};

/** One line of the standing reading, with, for a hold that needs the person, the sources it holds (each with its label and the
 * request that blocks it) so the line can offer the one action for each. */
export type StandingEntry = { words: string; why?: string; sources: { id: string; label: string; item?: string | null }[] };

/** The lines the header and setup say about all the reading, with what holds each: each hold with why and until when (said once
 * each, the sources it holds gathered under it), what waits its turn beside it, what is partly read, and the last successful
 * check. Empty while nothing is held or partial. */
export function standingEntries(s: Standing | null | undefined, t: Say, join: (names: string[]) => string): StandingEntry[] {
  const held = s?.held ?? [];
  const queued = s?.queued ?? [];
  const partial = s?.partial ?? [];
  // What is not up to date for a reason no other line gives: a source that is held or partly in has its own.
  const behind = (s?.behind ?? []).filter((label) => !partial.includes(label) && !queued.includes(label) && !held.some((h) => h.label === label));
  if (!s || (held.length === 0 && partial.length === 0 && behind.length === 0)) return [];
  const entries: StandingEntry[] = [];
  for (const h of held) {
    const words = holdWords(h.why, h.until, t);
    const source = { id: h.source, label: h.label, item: h.item };
    const same = entries.find((e) => e.words === words);
    if (same) same.sources.push(source);
    else entries.push({ words, why: h.why, sources: [source] });
  }
  const plain = (words: string): StandingEntry => ({ words, sources: [] });
  if (held.length > 0 && queued.length > 0) entries.push(plain(t("read.standing.queued", { list: join(queued) })));
  if (partial.length > 0) entries.push(plain(t("read.standing.partial", { list: join(partial) })));
  if (behind.length > 0) entries.push(plain(t("read.standing.behind", { list: join(behind) })));
  if (s.last_read_at) entries.push(plain(t("read.standing.last", { time: wallWhen(s.last_read_at) })));
  return onceEach(entries, (e) => e.words);
}

/** The lines alone, for a place that has no room for an action. */
export function standingLines(s: Standing | null | undefined, t: Say, join: (names: string[]) => string): string[] {
  return standingEntries(s, t, join).map((e) => e.words);
}

/** The parts of a source that say whether it was read once and what its latest try was. */
type FirstReadState = {
  label: string;
  enabled?: boolean;
  read_at?: string | null;
  account_state?: string | null;
  last?: { outcome: string; retry_at?: string | null } | null;
  /** A source whose older mail is being read, or that has looked back already, has had its first read. */
  older_read?: { gave_up?: boolean } | null;
  looked_back_to?: string | null;
  /** The reach chosen for the older mail ahead of the first read, in days; 0 for "not now". */
  full_read_chosen?: number | null;
};

/** Lines said to the person about one account, each said once: two sources of an account in the same state (its inbox and its sent
 * mail, both queued) give the same words, and one line per cause is the rule. The order of first appearance is kept. Every place
 * that lists an account's reading lines, or joins them into one message, passes them through this. */
export function onceEach<T>(lines: T[], words: (line: T) => string = (line) => String(line)): T[] {
  const seen = new Set<string>();
  return lines.filter((line) => {
    const said = words(line).trim();
    if (said === "" || seen.has(said)) return false;
    seen.add(said);
    return true;
  });
}

/** Whether a source's first read is still to come, so its account's card says what it is doing: it is on, its sign-in is good, it was
 * never read, and its latest try was none yet or the service asking to wait (any other outcome has its own line). */
export function firstReadPending(s: FirstReadState): boolean {
  if (s.enabled === false || s.read_at || s.account_state === "signed_out" || s.account_state === "expired") return false;
  if (s.older_read != null || s.looked_back_to) return false;
  return !s.last || s.last.outcome === "throttled";
}

/** Whether anything about these sources is still being read (a first read to come, or older mail queued, between slices or waiting),
 * so the screen that shows them looks again every few seconds. */
export function stillReading(sources: (FirstReadState & { older_read?: { gave_up?: boolean } | null })[]): boolean {
  return sources.some((s) => firstReadPending(s) || (s.older_read != null && !s.older_read.gave_up));
}

/** The lines for the sources of an account that were never read: one for those being taken a first look at, one for those the service
 * asked to wait on, with the earliest time. Empty when every source was read. */
export function firstReadLines(sources: FirstReadState[], t: Say): string[] {
  const pending = sources.filter(firstReadPending);
  const waiting = pending.filter((s) => s.last?.outcome === "throttled" && s.last.retry_at);
  const taking = pending.filter((s) => !waiting.includes(s));
  const lines: string[] = [];
  if (taking.length > 0) lines.push(t("read.first_look.taking"));
  if (waiting.length > 0) {
    const until = waiting.map((s) => s.last?.retry_at ?? "").sort()[0] ?? "";
    lines.push(t("read.first_look.waiting", { when: waitWhen(until, t) }));
  }
  // A reach chosen ahead of the first read: the older mail follows it, said once for the account.
  if (pending.some((s) => (s.full_read_chosen ?? 0) > 0)) lines.push(t("read.first_look.then_older"));
  return onceEach(lines);
}
