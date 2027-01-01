// What Today's list shows while it is held still (design 7.7). The list follows the data until the person works in it (the cursor or
// the pointer in it, a line open); from then on it keeps the lines that were on screen, in their places: a new line waits to be asked
// for, a line settled somewhere else stays as a ghost, and a line the person settled here goes at once. Which lines are the list's own
// is set by the side and the area the person picked: what was kept under one choice is never kept under another. Plain functions of
// what they are given, so the rules are tested without a screen.
import type { QueueLine } from "./today";

/** What a list belongs to: the side and the area the person picked, and their day. Two lists with different scopes share nothing, so a
 * list left open overnight, its pointer still in it, starts again in the morning: yesterday's lines go and the day's come in. */
export const scopeOf = (side: string, area: string | null, day = ""): string => JSON.stringify([side, area, day]);

/** What is remembered of the list from one drawing to the next, for one scope. */
export interface ListMemory {
  scope: string;
  /** Every line seen in this scope, as it last was, so a line that is gone can still be drawn as a ghost. */
  known: Map<string, QueueLine>;
  /** The lines the person acted on while the list was held: theirs go at once, never as ghosts. */
  touched: Set<string>;
  /** The keys on screen as of the last drawing, in order. */
  shown: string[];
  /** Whether the list was drawn with an answer in it; before that there is nothing to hold still. */
  drawn: boolean;
}

/** The keys a hold keeps, in order, and the scope they were kept in. */
export interface Hold {
  scope: string;
  keys: string[];
}

/** One line as drawn: `ghost` is one that is gone from the data and kept in its place until the person moves on. */
export interface HeldLine {
  line: QueueLine;
  ghost: boolean;
}

export const newMemory = (scope: string): ListMemory => ({ scope, known: new Map(), touched: new Set(), shown: [], drawn: false });

/** The memory for a scope with the data's lines taken in: the one there is, or, when the person picked another side or area, a new one. */
export function remember(memory: ListMemory, scope: string, lines: QueueLine[]): ListMemory {
  const now = memory.scope === scope ? memory : newMemory(scope);
  for (const line of lines) now.known.set(line.key, line);
  return now;
}

/** Whether a line that is gone from the data is kept as a ghost: one seen here that the person didn't settle themselves, unless it is of a
 * kind that never stays (`leaves`). */
export function staysAsGhost(memory: ListMemory, key: string, leaves: (line: QueueLine) => boolean): boolean {
  const old = memory.known.get(key);
  return !!old && !memory.touched.has(key) && !leaves(old);
}

/** What the list shows: the lines drawn, in order, and how many new ones wait behind "Show N new". `keys` is what is being kept, or null
 * when nothing holds the list and it follows the data. `working` is whether the person is working in the list now. A hold from another
 * scope holds nothing. */
export function heldList(given: { lines: QueueLine[]; scope: string; hold: Hold | null; working: boolean; memory: ListMemory; leaves: (line: QueueLine) => boolean }): { keys: string[] | null; shown: HeldLine[]; waiting: number } {
  const { lines, scope, hold, working, memory, leaves } = given;
  const same = memory.scope === scope;
  const keys = hold && hold.scope === scope ? hold.keys : working && same && memory.drawn && memory.shown.length > 0 ? memory.shown : null;
  if (keys === null) return { keys: null, shown: lines.map((line) => ({ line, ghost: false })), waiting: 0 };
  const live = new Map(lines.map((line) => [line.key, line]));
  const shown = keys.flatMap((key): HeldLine[] => {
    const now = live.get(key);
    if (now) return [{ line: now, ghost: false }];
    return staysAsGhost(memory, key, leaves) ? [{ line: memory.known.get(key)!, ghost: true }] : [];
  });
  return { keys, shown, waiting: lines.filter((line) => !keys.includes(line.key)).length };
}

/** The lines that stand in the place of one that is gone. The questions left of a move's group, once the group is down to one, stand in
 * the group's place: answering one row of two doesn't send the other behind "1 new · Show", and the line that was open stays open. A
 * review whose correction settled, and a question answered whose answer raises the next, is drawn as the line that names it in
 * `replaces`. A line the engine redraws as the lines of the same change (an Undo brings back what a review line counted as refused, and the
 * held items stand on their own lines) stands in the same way: the person is aiming at that change, so what they press is a live button. */
export function successorsOf(key: string, taken: string[], lines: QueueLine[], memory: ListMemory): string[] {
  const redone = lines.filter((line) => line.replaces?.includes(key) && line.key !== key && !taken.includes(line.key));
  if (redone.length > 0) return redone.map((line) => line.key);
  const old = memory.known.get(key);
  const request = old?.after_move?.request;
  const one = (same: (line: QueueLine) => boolean) => lines.filter((line) => same(line) && line.key !== key && !taken.includes(line.key)).slice(0, 1).map((line) => line.key);
  if (request) return one((line) => line.after_move?.request === request);
  if (!old?.request || !old.changeset) return [];
  return one((line) => line.request === old.request && line.changeset === old.changeset);
}

/** What the hold keeps once the data has changed: null when the person isn't working in the list or nothing was on screen in this scope,
 * else the lines that were kept, each in its place or with what stands in its place, and a line the person settled here and then took
 * back (Undo) in its place too: it is theirs, not a new line to wait. The same hold is given back when nothing in it changed. */
export function keptAfter(given: { lines: QueueLine[]; scope: string; hold: Hold | null; working: boolean; memory: ListMemory; leaves: (line: QueueLine) => boolean }): Hold | null {
  const { lines, scope, working, memory, leaves } = given;
  const hold = given.hold && given.hold.scope === scope ? given.hold : null;
  const base = hold?.keys ?? (memory.scope === scope ? memory.shown : []);
  if (!working || base.length === 0) return null;
  const now = new Set(lines.map((line) => line.key));
  // A line can take the place of two that went at once.
  let after = [
    ...new Set(
      base.flatMap((key) => {
        if (now.has(key)) return [key];
        const next = successorsOf(key, base, lines, memory);
        return next.length > 0 ? next : staysAsGhost(memory, key, leaves) ? [key] : [];
      }),
    ),
  ];
  for (const [at, { key }] of lines.entries()) {
    if (after.includes(key) || !memory.touched.has(key)) continue;
    const before = lines.slice(0, at).map((line) => line.key).filter((k) => after.includes(k));
    const place = before.length === 0 ? 0 : after.indexOf(before[before.length - 1]) + 1;
    after = [...after.slice(0, place), key, ...after.slice(place)];
  }
  return hold && after.length === hold.keys.length && after.every((key, i) => key === hold.keys[i]) ? hold : { scope, keys: after };
}
