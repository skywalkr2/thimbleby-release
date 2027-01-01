// The Timeline's arithmetic (design 7.7, "Timeline"): the ranges, which one a person last chose, where each item sits on its
// lane in pixels, and how items that would touch take separate rows. Plain functions of days and numbers, so the screen only
// draws. Days are yyyy-mm-dd text on the person's own calendar.
import { addDays, clockDay } from "./dates";
import { BOTH_MIN } from "./widths";

export type TimelineRange = "two_weeks" | "ten_weeks" | "quarter";
export const RANGES: readonly TimelineRange[] = ["two_weeks", "ten_weeks", "quarter"];
/** How many days each range is: a whole number of weeks (a quarter is thirteen). */
export const RANGE_DAYS: Record<TimelineRange, number> = { two_weeks: 14, ten_weeks: 70, quarter: 91 };

const KEY = "cockpit:schedule-timeline-range";
const isRange = (v: unknown): v is TimelineRange => typeof v === "string" && (RANGES as readonly string[]).includes(v);

/** The range remembered on this browser, or null when none was ever chosen (the workspace's setting then decides). */
export function storedRange(): TimelineRange | null {
  try {
    const saved = window.localStorage.getItem(KEY);
    if (isRange(saved)) return saved;
  } catch {
    // Storage can be blocked.
  }
  return null;
}

/** Remembers the range on this browser; when storage is blocked the pick lasts until the page is closed. */
export function rememberRange(range: TimelineRange): void {
  try {
    window.localStorage.setItem(KEY, range);
  } catch {
    // Storage can be blocked.
  }
}

/** A lane of at most this many rows draws every item. A taller one does while the lanes together fit `ALONE_ROWS`; then it keeps its place
 * and its weeks hold counts that open, instead of a staircase. */
export const GROUP_ROWS = 8;
/** The rows all lanes together may take before the busiest hold counts. */
export const ALONE_ROWS = 24;
/** The width, in pixels, of the column that names each lane. */
export const LABEL_W = 176;
/** The size of a button on a lane: the least a finger or a pointer can be asked to hit (WCAG 2.2, 2.5.8). */
export const TOUCH = 24;
/** The least room, in pixels, one day may have on a lane. With less, the timeline is a list by week instead: nothing scrolls
 * sideways. Items closer than a button are put on rows of their own, so a day this narrow still has room for them. */
export const PITCH_MIN = 10;

/** Whole days from one day to a later one (negative when it is earlier). */
export function daysBetween(from: string, to: string): number {
  const at = (iso: string) => {
    const [y, m, d] = clockDay(iso).split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  };
  return Math.round((at(to) - at(from)) / 86_400_000);
}

/** Whether a timeline of `days` days fits a frame `width` pixels wide with room for the lanes' names; a width not yet known
 * counts as enough. */
export function fitsTimeline(width: number | null, days: number): boolean {
  return width === null || width - LABEL_W >= days * PITCH_MIN;
}

/** The panel beside the lanes that holds an item's details, and the gap before it, in pixels. */
export const PANEL_W = 272;
export const PANEL_GAP = 16;
/** The least room one day may have on a lane that gives up width to the panel. */
export const PITCH_BESIDE = 6.5;

/** Whether the lanes of `days` days and the panel both have their room in a frame `width` pixels wide: the width any list needs to hold a
 * pane beside it, and days that still hold a week's count. A width not yet known counts as enough. */
export function panelBeside(width: number | null, days: number): boolean {
  return width === null || (width >= BOTH_MIN && width - PANEL_W - PANEL_GAP - LABEL_W >= days * PITCH_BESIDE);
}

/** What a busy week is ordered by: the days an item is on, whether it is a payment or a deadline, and whether nothing is left to do with it
 * (a parcel that has arrived, done work, an entry called off). */
export interface Weighed {
  start: string;
  end: string;
  /** The day it was due, for what is past due and held at today. */
  due?: string;
  must: boolean;
  over: boolean;
  title: string;
}

/** The items of a busy week, what matters most first: the payments and deadlines still ahead (or past due), then whatever else is open by
 * its day, then what has arrived or is done. */
export function weekOrder<T>(items: readonly T[], today: string, of: (item: T) => Weighed): T[] {
  const rank = (w: Weighed) => (w.over ? 2 : w.must && (w.due !== undefined || w.end >= today) ? 0 : 1);
  return items
    .map((item) => ({ item, w: of(item) }))
    .sort((a, b) => rank(a.w) - rank(b.w) || (a.w.due ?? a.w.start).localeCompare(b.w.due ?? b.w.start) || a.w.title.localeCompare(b.w.title))
    .map((x) => x.item);
}

/** The items on each week of a range, a thing over several weeks on each of them. */
export function byWeek<T extends { start: string; end: string }>(items: readonly T[], first: string, days: number): { first: string; items: T[] }[] {
  return weekStarts(first, days).map((week) => ({ first: week, items: items.filter((i) => i.start < addDays(week, 7) && i.end >= week) }));
}

export interface Placed<T> {
  item: T;
  /** Pixels from the left of the lane's track and from the top of its first row. */
  x: number;
  w: number;
  row: number;
  /** A thing on one day carries its title beside the mark; `flip` puts the title on the mark's left, where the right has no room. */
  point?: boolean;
  flip?: boolean;
  /** A range too short to hold its words: the pixels its bar takes at the end of the slot nearest its days; the title and dates sit beside it. */
  stub?: number;
  /** A range with no room for its words beside its bar on either side: its words go on a line of their own under the bar, so the item
   * takes two rows and the whole width of the track, and `stubAt` is the pixels from the track's left to where its bar starts. */
  below?: boolean;
  stubAt?: number;
}

/** The least width, in pixels, a range's bar needs to carry its dates and title inside it; a shorter one has them beside it. */
export const BAR_LABEL_MIN = 120;
/** The room a range's dates take beyond a single day's, in pixels. */
export const RANGE_DATES_EXTRA = 64;
/** The least room, in pixels, beside a range's bar for its dates and the start of its title; with less, the words go under the bar. */
export const BESIDE_MIN = RANGE_DATES_EXTRA + 48;

/** Pixels a title beside a mark takes, at most. */
export const LABEL_MAX = 172;
const LABEL_CHAR = 7;
/** The width a title takes beside a mark. */
/** The room a label's own padding and the gap between its day and its title take beyond the words. */
export const LABEL_PAD = 24;
export const labelWidth = (title: string, max: number = LABEL_MAX): number => Math.min(max, Math.ceil(title.length * LABEL_CHAR) + 6);

/** The least width, in pixels, of a label's day (its column's own least width). */
export const DATE_MIN = 44;

/** A label's words as drawn: the width of its day and of its title, in pixels, measured in the page's own fonts. */
export interface LabelWords {
  date: number;
  title: number;
}

/** The width a label's words take beside a mark, from their measured widths: the day whole, and the title up to `max`, past which it goes
 * to a second line. A title that fits on one line is given the room for it, so it never wraps while there is room. */
export const measuredLabelWidth = (words: LabelWords, max: number = LABEL_MAX): number => Math.ceil(Math.max(DATE_MIN, words.date) + Math.min(max, words.title)) + LABEL_SLACK;
/** A few pixels past the measured words, for the rounding of a drawn line. */
const LABEL_SLACK = 4;

let context: CanvasRenderingContext2D | null | undefined;
/** The width of `text` in `font` (a CSS font, as the page computes it), or null where nothing can measure text. */
export function textWidth(text: string, font: string): number | null {
  if (!font) return null;
  if (context === undefined) {
    try {
      context = typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
    } catch {
      context = null;
    }
  }
  if (!context) return null;
  context.font = font;
  return context.measureText(text).width;
}

/** The most a title beside a mark may take, by the frame's width: about 172 px at 1024 and 240 px at 1440 and wider, so a wide window
 * gives names their room. A name longer than that goes to a second line before it is cut. */
export function labelMaxFor(width: number | null): number {
  if (width === null || width <= 1024) return LABEL_MAX;
  return Math.round(LABEL_MAX + Math.min(1, (width - 1024) / 416) * (240 - LABEL_MAX));
}

/** Puts the items of one lane on rows. A thing on one day is a button centred on its day; one over several days is a bar from
 * its first day's start to its last day's end. An item takes the first row where nothing is within its reach, so nothing
 * overlaps and a lane grows by rows only as busy as it is. */
export function packLane<T extends { start: string; end: string }>(
  items: readonly T[],
  first: string,
  days: number,
  pitch: number,
  titleOf?: (item: T) => string,
  labelMax: number = LABEL_MAX,
  dateOf: (item: T) => string = (item) => item.start,
  /** The label's words measured in the page's fonts; where none are (a page that cannot measure), the title's letters are counted. */
  wordsOf?: (item: T) => LabelWords | null,
): { placed: Placed<T>[]; rows: number } {
  const room = (item: T, range: boolean): number => {
    const words = wordsOf?.(item);
    if (words) return measuredLabelWidth(words, labelMax);
    return (range ? RANGE_DATES_EXTRA : 0) + labelWidth(titleOf!(item), labelMax);
  };
  const total = days * pitch;
  const wanted = items.map((item) => {
    const from = Math.min(days - 1, Math.max(0, daysBetween(first, item.start)));
    const to = Math.min(days - 1, Math.max(from, daysBetween(first, item.end)));
    const span = (to - from + 1) * pitch;
    const w = Math.min(total, Math.max(TOUCH, span));
    const x = Math.min(total - w, Math.max(0, span >= TOUCH ? from * pitch : from * pitch + pitch / 2 - TOUCH / 2));
    if (to !== from && titleOf && span < BAR_LABEL_MIN) {
      // A range too short for its words keeps its bar and carries the dates and the title beside it, on the right or, where that runs out, the left.
      const bar = Math.max(TOUCH, span);
      const occupied = bar + LABEL_PAD + room(item, true);
      const startX = Math.min(total - bar, Math.max(0, from * pitch));
      // The right is the side the words go on; the left takes them when the right has less room for them, whichever side has more
      // when neither holds them whole, so a title is never left a sliver beside a bar that sits nearer one edge.
      const needs = occupied - bar;
      const rightRoom = total - (startX + bar);
      const leftRoom = startX;
      if (Math.max(rightRoom, leftRoom) - LABEL_PAD < BESIDE_MIN) return { item, x: 0, w: total, below: true, stub: bar, stubAt: startX };
      const flip = rightRoom < needs && (leftRoom >= needs || leftRoom > rightRoom);
      const left = flip ? Math.max(0, startX + bar - occupied) : startX;
      return { item, x: left, w: flip ? startX + bar - left : Math.min(occupied, total - startX), flip, stub: bar };
    }
    if (to !== from || !titleOf) return { item, x, w } as { item: T; x: number; w: number; point?: boolean; flip?: boolean; stub?: number; below?: boolean; stubAt?: number };
    // A mark on one day with its title beside it: the title goes on the right, or on the left when the right runs out.
    const dot = Math.min(total - TOUCH, Math.max(0, from * pitch + pitch / 2 - TOUCH / 2));
    const occupied = TOUCH + LABEL_PAD + room(item, false);
    const flip = dot + occupied > total;
    const left = flip ? Math.max(0, dot + TOUCH - occupied) : dot;
    return { item, x: left, w: flip ? dot + TOUCH - left : occupied, point: true, flip };
  });
  // Items that begin on the same place (past ones are all held at the left edge) stack by their own date, which `dateOf` names, earliest on top, then the wider first.
  wanted.sort((a, b) => a.x - b.x || dateOf(a.item).localeCompare(dateOf(b.item)) || b.w - a.w);
  const ends: number[] = [];
  const placed = wanted.map((p) => {
    // An item whose words are under its bar takes two rows, both free where it is.
    const span = p.below ? 2 : 1;
    let row = 0;
    while (Array.from({ length: span }, (_, k) => ends[row + k] ?? 0).some((end) => end > p.x)) row++;
    for (let k = 0; k < span; k++) ends[row + k] = p.x + p.w;
    return { ...p, row };
  });
  return { placed, rows: Math.max(1, ends.length) };
}

export interface Run {
  /** The first and last day of a run of days off of one kind, and the words that say why. */
  from: string;
  to: string;
  kind: string;
  reason: string;
}

/** Days off as runs: consecutive days of one kind with the same reason are one stretch. */
export function runsOf(days: readonly { day: string; kind: string; reason: string }[]): Run[] {
  const sorted = [...days].sort((a, b) => a.kind.localeCompare(b.kind) || a.day.localeCompare(b.day));
  const runs: Run[] = [];
  for (const d of sorted) {
    const last = runs[runs.length - 1];
    if (last && last.kind === d.kind && last.reason === d.reason && addDays(last.to, 1) === d.day) last.to = d.day;
    else runs.push({ from: d.day, to: d.day, kind: d.kind, reason: d.reason });
  }
  return runs;
}

/** The week each day belongs to, as the first day of the weeks the range is cut into, `first` and every seventh day after. */
export function weekStarts(first: string, days: number): string[] {
  return Array.from({ length: Math.ceil(days / 7) }, (_, n) => addDays(first, n * 7));
}

/** A title with places to break in its longer words, for a column narrower than they are: before a consonant that starts a syllable, never within
 * two letters of an end. A browser writes the hyphen only where it does break. */
export function breakable(title: string): string {
  return title.replace(/[a-z]{6,}/gi, (word) => word.replace(/(?<=^[a-z]*[aeiouy][b-df-hj-np-tv-xz]?)(?=(?:[b-df-gj-np-tv-xz]|ch|sh|th|s[cklmnptw]|str|[bcfgp][lr]|[dt]r)[aeiouy][a-z])/gi, (_, at: number) => (at >= 2 ? "\u00ad" : "")));
}
