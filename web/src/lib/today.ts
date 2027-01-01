// What Today's queue holds, counted and grouped in one place so the heading, the menu's count and the rows agree
// (design 7.7): the lines the engine ranks and every other row Today draws (`today-rows.ts`). A line
// folded away (the week) is not counted.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "./api";
import { chosenArea, inArea, useStoredArea, type AreaChoice } from "./area-filter";
import { onAnySide, onSide, sideOfChoice, useSideFilter, type SideChoice } from "./sides";
import { useStageToday } from "../components/StageToday";
import { useActToday } from "./acts";
import { sidesOfAccount, useAccountHealth, useAccountToday } from "./account-today";
import { useReadingOff } from "./reading-off";
import { useReminderWhere } from "./reminder-where";
import { ofNoSide, rowsOf, type TodayRow } from "./today-rows";

/** How many lines a card of Today's rail holds before one line says how many more there are, so the rail is never longer than
 * the queue beside it, when the setting (`ui.today.rail_rows`) is not known yet. */
export const RAIL_ROWS_DEFAULT = 3;

/** How many rows each card of Today's rail shows (`ui.today.rail_rows`), read from the runtime configuration the app holds. */
export function useRailRows(): number {
  const rc = useQuery({ queryKey: ["runtime-config"], queryFn: api.runtimeConfig, enabled: false, staleTime: Infinity });
  const rows = rc.data?.rail_rows;
  return rows && rows > 0 ? Math.floor(rows) : RAIL_ROWS_DEFAULT;
}

/** From how many things that need the person Today is a heavy day, and how many lines each group then shows before its button for
 * the rest (`ui.today.heavy_day_from`, `ui.today.group_rows`), when the settings are not known yet. */
export const HEAVY_DAY_DEFAULT = 30;
export const GROUP_ROWS_DEFAULT = 5;

export function useHeavyDay(): { from: number; rows: number } {
  const rc = useQuery({ queryKey: ["runtime-config"], queryFn: api.runtimeConfig, enabled: false, staleTime: Infinity });
  const from = rc.data?.heavy_day_from;
  const rows = rc.data?.group_rows;
  return { from: from && from > 0 ? Math.floor(from) : HEAVY_DAY_DEFAULT, rows: rows && rows > 0 ? Math.floor(rows) : GROUP_ROWS_DEFAULT };
}

/** The lines no short list puts behind "Show N more": a meeting about to start, and the person's own to-dos for today, which are
 * only ever a few lines (`ui.today.due_lines`). */
export const neverTucked = (line: QueueLine): boolean => line.kind === "meeting_prep" || line.kind === "todo_now";

/** The keys of the lines a heavy day tucks behind "Show N more": in each group but setup, the lines after its first `rows`, unless
 * the person opened that group. Every line is counted, whatever its kind; what is for today is never tucked. */
export function tuckedLines(lines: QueueLine[], rows: number, opened: ReadonlySet<string>): Set<string> {
  const tucked = new Set<string>();
  for (const group of GROUPS) {
    if (group === "setup" || opened.has(group)) continue;
    for (const line of inGroup(lines, group).slice(rows)) if (line.kind !== "todo_now") tucked.add(line.key);
  }
  return tucked;
}

/** From this many questions about people, they stand together under one row that says how many there are; fewer are plain rows. */
export const QUESTIONS_FOLD_FROM = 3;

/** Whether a line asks who something is from, which side it or they are on, or whether two entries are one person. */
export const asksAboutPeople = (line: QueueLine): boolean => line.kind === "whose" || line.kind === "same_person";

export type QueueLine = S["QueueLineView"];
export type QueueGroupName = QueueLine["group"];

/** The groups in the order the engine ranks them (6.15); the screen never ranks. "Finish setting up" is last and is not among what
 * needs the person (design 7.7). */
export const GROUPS: readonly QueueGroupName[] = ["decide", "risk", "review", "send", "setup"];

/** Whether a line is a gap in setup: it is listed under "Finish setting up" and never counted among the things that need the person. */
export const isSetupLine = (line: QueueLine): boolean => line.group === "setup";

/** Whether a line only suggests something: a new area of the person's life. It comes after what they have to do and is not counted. */
export const isSuggestedArea = (line: QueueLine): boolean => line.kind === "area";

/** From this many suggested areas, they stand under one row that says how many there are. */
export const AREAS_FOLD_FROM = 2;

/** Whether a line needs the person: what setup has not finished and what is only suggested doesn't. */
export const needsPerson = (line: QueueLine): boolean => !isSetupLine(line) && !isSuggestedArea(line);

/** The kinds of line whose words are a count ("3 things need you"): with a count of zero there is nothing to say, so the
 * line is not shown. */
const COUNTED: ReadonlySet<QueueLine["kind"]> = new Set([
  "first_go",
  "catch_up_go",
  "intake_go",
  "intake_review",
  "batches",
  "restart",
  "paused",
  "limit",
  "borrow",
  "offline",
  "overdue",
  "todo_now",
  "review",
  "people_offers",
  "send",
  "sends",
  "nudge",
  "stale",
  "unfiled",
  "moved",
  "terms",
  "since_yesterday",
]);

/** Whether a line has something to count: a line that counts things and holds none is left out. */
export const hasSomething = (line: QueueLine): boolean => !COUNTED.has(line.kind) || line.count > 0;

/** Several to-dos nobody has touched are one line ("3 to-dos untouched, the longest for 42 days"), in the place of the first of them: the
 * line says the fact once and opens To-dos, where each is kept or dropped. One stale to-do stays its own line with its choices. */
export function foldStale(lines: QueueLine[]): QueueLine[] {
  const stale = lines.filter((line) => line.kind === "stale" && line.count > 0);
  if (stale.length < 2) return lines;
  const folded: QueueLine = {
    ...stale[0],
    key: "stale",
    count: stale.length,
    actions: stale.flatMap((line) => line.actions ?? []),
    waiting_days: Math.max(...stale.map((line) => line.waiting_days ?? 0)),
    subject: null,
    choices: [],
  };
  return lines.flatMap((line) => (line === stale[0] ? [folded] : line.kind === "stale" && line.count > 0 ? [] : [line]));
}

/** The line that holds several to-dos for today, narrowed to the ones in an area of the person's life: its to-dos may be in
 * several, so the ones elsewhere leave it, and one that is left alone is its own line. Any other line is as it was. */
export function narrowedTo(line: QueueLine, area: AreaChoice): QueueLine[] {
  if (area === "all" || line.kind !== "todo_now" || !(line.parts ?? []).length) return [line];
  const parts = (line.parts ?? []).filter((part) => inArea(part, area));
  if (parts.length < 2) return parts;
  const states = new Set(parts.map((part) => part.state));
  return [{ ...line, parts, area, area_name: parts[0]?.area_name, count: parts.length, actions: parts.flatMap((part) => part.actions ?? []), state: states.size > 1 ? "mixed" : parts[0]?.state }];
}

/** The queue's lines; with a side picked, only that side's and the lines that belong to neither (the app's own). */
export function useQueue(side: SideChoice = "all") {
  const picked = useStoredArea();
  return useQuery({
    // A named side is asked of the server, which ranks and words each row from that side's work only.
    queryKey: ["today", "queue", sideOfChoice(side) ?? "all"],
    queryFn: () => api.todayQueue(sideOfChoice(side)),
    // The area filter narrows to one area of life when the person picked one that some line is in.
    select: (lines) => {
      const area = chosenArea(lines, picked);
      return foldStale(lines.flatMap((line) => narrowedTo(line, area)).filter((line) => hasSomething(line) && (line.sides?.length ? onAnySide(line.sides, side, line.views) : onSide(line.side, side, line.views, !!line.project_name)) && inArea(line, area)));
    },
  });
}

/** The reads besides the queue's own that Today's rows come from, each with the words for it when it fails. */
interface Source {
  key: "sends" | "addons" | "stages" | "reminders" | "sources";
  reads: ReadonlyArray<{ isPending: boolean; isError: boolean; data: unknown; error: unknown; refetch: () => unknown }>;
}

/** Every row Today draws besides the queue's lines, in the order drawn, with the reads they come from: the list draws `rows`, the count is
 * their number, and the empty card waits for `sources`. All three come from here, so none can leave out what another has. */
export function useTodayRows(side: SideChoice = "all"): { rows: TodayRow[]; sources: Source[] } {
  const plugins = useQuery({ queryKey: ["plugin-today"], queryFn: api.pluginToday });
  const health = useAccountHealth();
  const { accounts } = useAccountToday(side);
  const stage = useStageToday();
  const outgoing = useActToday();
  const reminders = useReminderWhere();
  const readingOff = useReadingOff();
  return {
    rows: rowsOf({ accounts, stage, acts: outgoing.lines, reminders: reminders.data, readingOff: readingOff.off, plugins: plugins.data ?? [] }),
    sources: [
      { key: "sends", reads: [outgoing.read] },
      { key: "addons", reads: [plugins] },
      { key: "stages", reads: stage.reads },
      { key: "reminders", reads: [reminders] },
      { key: "sources", reads: [health, ...readingOff.reads.filter((read) => read !== health)] },
    ],
  };
}

/** How many lines need the person: the queue's (setup gaps and suggested areas aside) and every other row Today draws. Null until the queue has answered, so the
 * menu shows no number rather than a wrong one. Every place that says how much needs the person asks this, so all say one number. */
export function useTodayCount(side: SideChoice = "all"): number | null {
  const queue = useQueue(side);
  const { rows } = useTodayRows(side);
  const failed = useTodayReadFailures().length > 0;
  const pending = useTodayReadsPending();
  if (!queue.data) return null;
  const count = queue.data.filter(needsPerson).length + rows.length;
  // A read that failed or has not answered counts as nothing known, never as nothing: a zero from reads that could not
  // answer yet is "can't tell", so the empty card waits until every read has answered.
  return count === 0 && (failed || pending) ? null : count;
}

/** Whether any read Today's count depends on is still loading (no answer yet, and not failed). */
export function useTodayReadsPending(): boolean {
  const queue = useQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue() });
  const { sources } = useTodayRows();
  return queue.isPending || sources.some((source) => source.reads.some((read) => read.isPending));
}

/** A read Today depends on that failed, with the words for what it was and the error it failed with. */
export interface ReadFailure {
  key: Source["key"];
  /** The wording-sheet key of what could not be checked ("queue.read_failed.sends"). */
  wording: string;
  error: unknown;
  retry: () => void;
}

/** The reads besides the queue's own that Today's count and empty card depend on, as far as they have failed and not answered since:
 * what waits to go out, the add-ons' lines, the stages' tasks, how reminders go and the sources. Empty when every one answered. */
export function useTodayReadFailures(): ReadFailure[] {
  return useTodayRows().sources.flatMap(({ key, reads }) => {
    const bad = reads.find((read) => read.isError);
    return bad ? [{ key, wording: `queue.read_failed.${key}`, error: bad.error, retry: () => reads.forEach((read) => void read.refetch()) }] : [];
  });
}

/** A side is picked and nothing of its own needs the person: what remains is the app's own lines, which belong to no side and stay
 * under every choice. The heading, the list's empty card and the lines agree on it, so none counts those as the side's. */
export function useSideBare(): boolean {
  const filter = useSideFilter();
  const queue = useQueue(filter.picked);
  const { rows } = useTodayRows(filter.picked);
  const count = useTodayCount(filter.picked);
  const own = (queue.data ?? []).filter(needsPerson);
  return (
    filter.choice !== "all" &&
    count !== null &&
    count > 0 &&
    own.every((line) => line.side == null && !(line.sides ?? []).length) &&
    rows.every((row) => ofNoSide(row, sidesOfAccount))
  );
}

/** The lines of one group, in the engine's order. */
export function inGroup(lines: QueueLine[], group: QueueGroupName): QueueLine[] {
  return lines.filter((line) => line.group === group);
}

/** Whether the lines name more than one project, which is when a row names its own. */
export function mixesProjects(lines: QueueLine[]): boolean {
  return new Set(lines.map((line) => line.project).filter(Boolean)).size > 1;
}
