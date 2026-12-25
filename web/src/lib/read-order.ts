// The order Today's reads are asked in. The browser makes only a few requests at a time and the server answers heavy reads one
// at a time, so every read asked beside the first screen's reads slows the first screen down. While Today's first screen is
// being read, the other reads (the menu's counts, the brief, the week ahead, the other cards) wait for it, and go once the
// first screen's reads have answered. The list is the server's (`api/first_screen.py`); a test keeps the two the same.

/** The routes Today's first screen is drawn from, as the page asks for them (no leading slash, no query). */
export const FIRST_SCREEN_PATHS: ReadonlySet<string> = new Set([
  "today/queue",
  "plugin-today",
  "watch/account-health",
  "reminders/where",
  "stages/records",
  "stages/ready",
  "stages/requests",
  "acts",
  "setup",
  "status",
  "me",
]);

/** The small reads the first screen's lines are drawn with (which sides there are, the views, the screen's settings), and the read a
 * person's own opening of Hand in, Ask or a record's conversation makes (where the words would go, which that control waits for before it
 * can send): they are never held behind the first screen, since the lines cannot be drawn, nor the control used, without them, and they
 * do not hold the others. */
export const DRAWN_WITH_PATHS: ReadonlySet<string> = new Set(["setup/business", "projects", "views", "runtime-config", "disclosure"]);

/** The most a read waits behind the first screen, in milliseconds, so a first-screen read that never answers holds nothing for good. */
export const MAX_HOLD_MS = 8000;

/** How long after Today opens with none of its first-screen reads asked for the others are let go. */
const NOTHING_ASKED_MS = 50;

let armed = false;
let inFirst = 0;
let epoch = 0;
let sawFirst = false;
let waiters: Array<() => void> = [];
let releaseTimer: ReturnType<typeof setTimeout> | null = null;

const routeOf = (path: string): string => path.split("?")[0].replace(/^\/+/, "");

/** Whether a read (by the path the client asks for) belongs to the first screen. */
export const isFirstScreenRead = (path: string): boolean => FIRST_SCREEN_PATHS.has(routeOf(path));

/** The reads made by something the person opened (Ask, a record's page, a record's conversation, a change opened from a Today line): the
 * person is waiting for them, so they never wait behind the first screen. The header's yes or no (`changes/any`) is not one of them. */
export const OPENED_BY_PERSON: readonly RegExp[] = [
  /^asks$/,
  /^record-pages\/[^/]+$/,
  /^records\/[^/]+\/[^/]+\/conversation$/,
  /^changes\/(?!any$)[^/]+$/,
  /^changes\/asking\/[^/]+$/,
];

/** Whether a read goes at once while the first screen is read: its own reads, the small ones its lines are drawn with, and the reads of
 * something the person opened. */
export const goesFirst = (path: string): boolean => {
  const route = routeOf(path);
  return isFirstScreenRead(path) || DRAWN_WITH_PATHS.has(route) || OPENED_BY_PERSON.some((p) => p.test(route));
};

function release(): void {
  // Reads of the first screen that are still out belong to the hold that ended: they do not hold the next one.
  epoch += 1;
  inFirst = 0;
  armed = false;
  if (releaseTimer !== null) clearTimeout(releaseTimer);
  releaseTimer = null;
  const go = waiters;
  waiters = [];
  go.forEach((fn) => fn());
}

/** Today is being opened: reads that are not its first screen's wait until that has answered. Called while the screen draws, before any
 * read of the page starts, so the menu's counts that mount beside it wait too. */
export function holdOthersForFirstScreen(): void {
  if (armed) return;
  armed = true;
  sawFirst = false;
  if (releaseTimer !== null) clearTimeout(releaseTimer);
  releaseTimer = setTimeout(release, MAX_HOLD_MS);
  // Nothing of the first screen was asked for (every read is fresh): nothing to wait for.
  setTimeout(() => {
    if (armed && inFirst === 0 && !sawFirst) release();
  }, NOTHING_ASKED_MS);
}

/** Today was left: the other reads are no longer held for it. */
export function stopHoldingOthers(): void {
  release();
}

/** A first-screen read starts; `done` says it ended, with an answer or without. Others are let go once none is on its way. */
export function noteFirstScreenRead(): () => void {
  inFirst += 1;
  sawFirst = true;
  const mine = epoch;
  let ended = false;
  return () => {
    if (ended || mine !== epoch) return;
    ended = true;
    inFirst -= 1;
    // A read that the first screen asks for only after another answered starts within a turn of that answer.
    if (inFirst === 0) setTimeout(() => armed && inFirst === 0 && sawFirst && release(), 0);
  };
}

/** Resolves when a read that is not the first screen's may start. */
export function waitForFirstScreen(): Promise<void> {
  if (!armed) return Promise.resolve();
  return new Promise((resolve) => waiters.push(resolve));
}

/** For tests: forgets the hold. */
export function resetReadOrder(): void {
  sawFirst = false;
  release();
}
