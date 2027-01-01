// What Today's brief card picks out of a brief (design 7.7, "The brief card"): the one sentence it opens with, the groups in their order,
// the few lines shown before "Show N more", and the lines it keeps while it is read. The words of a line are the card's; nothing here
// holds any of its own, and nothing here draws.
import type { S } from "./api";

type Brief = S["BriefView"];
type Line = S["BriefLineView"];

/** One line as the card draws it: its words, its day in words, and what it is about. */
export interface Shown {
  key: string;
  /** The to-do the line is about, when the line only matters while that to-do is open. */
  todo: string | null;
  /** What the line is about, so the same thing never shows in two groups; null for a line about no one record. */
  record: string | null;
  words: string;
  /** Its day or time, said beside the words; empty when the words say it, or there is none. */
  when: string;
  side: string | null;
  /** Said in the side's place, whatever the other lines are on. */
  note?: string;
  line?: Line;
  /** For a row of the week ahead: the page it opens. */
  href?: string;
  /** The line asks something of its own, so it shows even when a line before it is about the same thing. */
  asks?: boolean;
}

export interface ShownGroup {
  key: string;
  lines: Shown[];
  /** How many more the server left out. */
  more: number;
}

/** What the card says first: a line's own news, or words about no one line. */
export interface Lead {
  words: string;
  about: Shown | null;
}

/** The lines the card opens on, and the most groups they stand in. */
export const MOST_LINES = 5;
export const MOST_GROUPS = 3;
/** The longest sentence the card opens with: three lines of it at the narrowest width it stands in one column. */
export const SENTENCE_MOST = 160;

/** The groups of each form, in the order they are read. A group not named here comes after them. */
const ORDER: Record<string, readonly string[]> = {
  morning: ["risk", "changed", "prepare", "yes", "today"],
  evening: ["carried", "done", "waiting", "moved", "tomorrow"],
};

export function inOrder<G extends { key: string }>(form: string, groups: G[]): G[] {
  const order = ORDER[form] ?? [];
  const place = (g: G) => (order.includes(g.key) ? order.indexOf(g.key) : order.length);
  return [...groups].sort((a, b) => place(a) - place(b));
}

/** Kinds whose line is itself the news that something is over, so it is never marked as over. */
const OVER_KINDS = new Set(["closed", "done"]);

/** The to-do a line is about, none for a line that tells of its end. */
export const todoOf = (line: Line): string | null => (OVER_KINDS.has(line.kind) ? null : (line.todo ?? (line.link?.kind === "action" ? line.link.id : null)));

/** What a line is about: its to-do, else the record it opens, else Today's line. */
export function recordOf(line: Line): string | null {
  if (line.todo) return `action:${line.todo}`;
  if (line.link) return `${line.link.kind}:${line.link.id}`;
  return line.queue ? `line:${line.queue}` : null;
}

/** The groups with each record in the first of them that has it, and nothing the sentence says already. Another change to the thing the
 * sentence is about stays in the sentence's own group: it is news of its own. A line that asks something of its own always stays. */
export function withoutRepeats(groups: ShownGroup[], lead: Shown | null, said: readonly string[] = []): ShownGroup[] {
  const seen = new Set<string>(lead?.record ? [lead.record] : []);
  const out: ShownGroup[] = [];
  for (const group of groups) {
    const own = !!lead && group.lines.some((x) => x.key === lead.key);
    const lines = group.lines.filter((x) => x.key !== lead?.key && !said.includes(x.key) && !(!x.asks && x.record && seen.has(x.record) && !(own && x.record === lead.record)));
    for (const x of lines) if (x.record) seen.add(x.record);
    if (lines.length > 0 || group.more > 0) out.push({ ...group, lines });
  }
  return out;
}

/** The groups the card opens on: one line for each of the first three, and what room is left filled from the top. A single line that
 * would be left over is shown, since the button for it takes as much room. `hidden` is how many lines are not. */
export function opening(groups: ShownGroup[], most = MOST_LINES): { groups: ShownGroup[]; hidden: number } {
  const count = (list: ShownGroup[]) => list.reduce((n, g) => n + g.lines.length, 0);
  const first = groups.filter((g) => g.lines.length > 0).slice(0, MOST_GROUPS);
  let room = most - first.length;
  const shown = first.map((group) => {
    const more = Math.min(room, group.lines.length - 1);
    room -= more;
    return { ...group, lines: group.lines.slice(0, 1 + more) };
  });
  const hidden = count(groups) - count(shown);
  return hidden <= 1 ? { groups, hidden: 0 } : { groups: shown, hidden };
}

/** Kinds that say how things stand, or what the person did themselves: one that turns up while the card is read is no news. */
const STANDING = new Set(["on_today", "carried", "carried_late", "moved_ahead", "waiting"]);

/** The lines of the brief that are open now. */
const openLines = (data: Brief): Line[] => data.sections.flatMap((s) => s.lines).filter((x) => !x.closed);

/** Every line a brief has now, by key: what the card was drawn from. */
export const linesOf = (data: Brief): string[] => openLines(data).map((x) => x.key);

/** How many of the lines the card would draw now came after the ones it was drawn from. */
export function newSince(now: ShownGroup[], lead: Shown | null, had: ReadonlySet<string>): number {
  const lines = [...(lead ? [lead] : []), ...now.flatMap((g) => g.lines)].flatMap((x) => (x.line ? [x.line] : []));
  return new Set(lines.filter((x) => !had.has(x.key) && !STANDING.has(x.kind) && !(x.kind === "done" && x.you)).map((x) => x.key)).size;
}

const NEWS = new Set(["news", "moved", "requested_action", "invitation"]);

/** The lines a morning may open with, the most important first: news, moves and requests, what to watch out for, what is coming up, what
 * someone else closed, then details read in a mail. One about something finished, or on Today's list above, is not among them. */
export function leadLines(data: Brief, onToday: (line: Line) => boolean): Line[] {
  const of = (key: string) => data.sections.find((s) => s.key === key)?.lines ?? [];
  const changed = of("changed");
  return [
    ...changed.filter((x) => NEWS.has(x.kind)),
    ...of("risk"),
    ...of("prepare"),
    ...(data.next_meeting ? [data.next_meeting] : []),
    ...changed.filter((x) => x.kind === "closed"),
    ...changed.filter((x) => x.kind === "fact"),
  ].filter((x) => !x.closed && !onToday(x));
}

/** Whether words can be the card's sentence: whole, and short enough to be read as one. */
export const fitsLead = (words: string): boolean => words.length > 0 && words.length <= SENTENCE_MOST && !words.includes("…");
