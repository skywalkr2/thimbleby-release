// The rows Today draws after (and among) the queue's own lines, as one list (design 7.7): the accounts that aren't being read, the
// stages' tasks, what failed on its way out, reminders that have stopped, connections whose add-on isn't running, and the lines the
// add-ons add. The list on screen draws this and Today's count is its length with the queue's lines, so a row can't be drawn and not
// counted. A new kind of row is a new kind here: what draws the rows (`TodayQueue`) names every kind, and the type check says when one is missing.
import type { S } from "./api";
import type { AccountSource, AccountState } from "./connections";
import type { ActLine } from "./acts";
import type { ReadingOff } from "./reading-off";
import { staleForm, type ReminderWhere } from "./reminder-where";
import type { useStageToday } from "../components/StageToday";

type Stage = ReturnType<typeof useStageToday>;
export type PluginLine = S["TodayLineView"];

/** One row, with where the list draws it: `risk` right after the lines that rank ahead of an undated risk, `list` at the end of the
 * list, `apart` under the add-ons' own heading after it. */
export type TodayRow = { key: string; place: "risk" | "list" | "apart" } & (
  | { kind: "account"; account: AccountState<AccountSource> }
  | { kind: "go"; waiting: Stage["waiting"][number] }
  | { kind: "move"; move: Stage["moves"][number] }
  | { kind: "act"; act: ActLine }
  | { kind: "reminders"; view: ReminderWhere }
  | { kind: "reading_off"; off: ReadingOff }
  | { kind: "plugin"; line: PluginLine }
);

/** The kinds that are the app's own and belong to no side, so they stay under every choice of side. */
const OF_NO_SIDE: ReadonlySet<TodayRow["kind"]> = new Set(["reminders", "reading_off"]);
export const ofNoSide = (row: TodayRow, sidesOf: (account: AccountState<AccountSource>) => string[]): boolean =>
  row.kind === "account" ? sidesOf(row.account).length === 0 : OF_NO_SIDE.has(row.kind);

const ACT_ORDER = ["decide", "risk"] as const;
const PLUGIN_ORDER = ["decide", "risk", "review", "send"] as const;

/** An add-on's lines in the order they are drawn: soonest first, then by their words. */
export const soonest = (a: PluginLine, b: PluginLine): number => (a.until ?? "9999").localeCompare(b.until ?? "9999") || a.text.localeCompare(b.text);

/** The rows, in the order they are drawn. */
export function rowsOf(given: {
  accounts: AccountState<AccountSource>[];
  stage: Pick<Stage, "waiting" | "moves">;
  acts: ActLine[];
  reminders: ReminderWhere | undefined;
  readingOff: ReadingOff[];
  plugins: PluginLine[];
}): TodayRow[] {
  const added = (group: PluginLine["group"] | null, place: TodayRow["place"]) =>
    given.plugins.filter((line) => (line.group ?? null) === group).sort(soonest).map((line): TodayRow => ({ kind: "plugin", key: `plugin:${line.plugin}:${line.id}`, place, line }));
  return [
    ...given.accounts.map((account): TodayRow => ({ kind: "account", key: `account:${account.key}`, place: "risk", account })),
    ...given.stage.waiting.map((waiting): TodayRow => ({ kind: "go", key: `go:${waiting.request.id}`, place: "list", waiting })),
    ...given.stage.moves.map((move): TodayRow => ({ kind: "move", key: `move:${move.record.kind}/${move.record.id}`, place: "list", move })),
    ...ACT_ORDER.flatMap((group) => given.acts.filter((line) => line.group === group)).map((act): TodayRow => ({ kind: "act", key: `act:${act.act.id}`, place: "list", act })),
    ...(given.reminders && staleForm(given.reminders) ? [{ kind: "reminders", key: "reminders", place: "list", view: given.reminders } as TodayRow] : []),
    ...given.readingOff.map((off): TodayRow => ({ kind: "reading_off", key: `reading-off:${off.plugin}`, place: "list", off })),
    ...PLUGIN_ORDER.flatMap((group) => added(group, "list")),
    ...added(null, "apart"),
  ];
}
