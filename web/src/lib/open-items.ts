// The to-dos and questions screen's filters, in one place so the screen and its tests agree (design 7.5): a list is
// narrowed by project, by person and by state, each chosen from a list built from what is open, never typed.
import type { S } from "./api";
import { clockDay } from "./dates";

export type OpenAction = S["OpenActionView"];
export type OpenQuestion = S["OpenQuestionView"];

export interface Filters {
  project: string;
  person: string;
  state: string;
}

export const NO_FILTERS: Filters = { project: "", person: "", state: "" };

/** The states an action can be filtered by, in the order the list offers them. */
export const ACTION_STATES: ReadonlyArray<OpenAction["state"]> = ["overdue", "stale", "on_hold", "no_owner"];
/** The states a question can be filtered by. */
export const QUESTION_STATES: ReadonlyArray<OpenQuestion["state"]> = ["yours", "waiting", "not_sent", "later"];

// A Today line that sends the person here with a state already chosen ("Look over" on the stale to-dos) leaves it here
// for the screen that mounts next, which takes it once.
let pending: Partial<Filters> | null = null;

export function chooseFilters(filters: Partial<Filters>): void {
  pending = filters;
}

export function takeFilters(): Filters {
  const now = { ...NO_FILTERS, ...(pending ?? {}) };
  pending = null;
  return now;
}

export function actionsShown(rows: OpenAction[], f: Filters): OpenAction[] {
  return rows.filter(
    (a) =>
      (!f.project || a.project === f.project) &&
      (!f.person || a.owners.some((o) => o.person === f.person)) &&
      (!f.state || a.state === f.state),
  );
}

export function questionsShown(rows: OpenQuestion[], f: Filters): OpenQuestion[] {
  return rows.filter(
    (q) =>
      (!f.project || (q.projects ?? []).includes(f.project)) &&
      (!f.person || q.to === f.person) &&
      (!f.state || q.state === f.state),
  );
}

/** The owners an action has after one owner is replaced by another: the new person acts for the team the old one did, the
 * others stay, and a person already among them is not listed twice. With one owner the new person simply takes over. */
export function ownersAfter(owners: OpenAction["owners"], from: string, to: string): Array<{ person: string; team?: string }> {
  const out: Array<{ person: string; team?: string }> = [];
  for (const o of owners) {
    const person = o.person === from ? to : o.person;
    if (out.some((x) => x.person === person)) continue;
    out.push(o.team ? { person, team: o.team } : { person });
  }
  return out;
}

/** The groups the to-dos list is drawn in, in order. */
export const TODO_GROUPS = ["overdue", "today", "coming", "waiting"] as const;
export type TodoGroup = (typeof TODO_GROUPS)[number];

/** The group a to-do is in: late ones first, then what waits on someone else (a to-do the person doesn't have to do),
 * then what is due today, and everything else as coming up. A to-do with no day is coming up. `today` is the day, as an ISO date. */
export function groupOf(a: OpenAction, today: string): TodoGroup {
  if (a.state === "overdue") return "overdue";
  if (a.needs_you === false) return "waiting";
  if (a.due && clockDay(a.due) <= today) return "today";
  return "coming";
}

/** The rows by group in the list's order, leaving out a group with none. Within a group the rows keep the order they came in. */
export function groupActions(rows: OpenAction[], today: string): Array<{ group: TodoGroup; rows: OpenAction[] }> {
  return TODO_GROUPS.map((group) => ({ group, rows: rows.filter((a) => groupOf(a, today) === group) })).filter((g) => g.rows.length > 0);
}

/** How many of the rows are due today, for the line under the title: the same to-dos Today, the brief and the evening say. A day
 * still to be checked is not a deadline, and one with no owner is nobody's yet. */
export const dueToday = (rows: OpenAction[], today: string): number => rows.filter((a) => a.state !== "overdue" && a.state !== "no_owner" && !a.due_check && !!a.due && clockDay(a.due) === today).length;

/** Whether a question is put to the person (its tab is "Questions for you"), not one they asked of someone else ("Asked by
 * you"). The server marks it `yours`; a row that says it waits on the person is theirs as well. */
export function forYou(q: Pick<OpenQuestion, "yours" | "state">): boolean {
  return !!q.yours || q.state === "yours";
}

/** What waits on the person across To-dos: their own to-dos (the server marks each `needs_you`) and the questions put to them.
 * The tabs, the line under the title and the side menu's badge all say these numbers, so the badge is always their sum. */
export function workCounts(actions: OpenAction[], questions: Array<{ state: string }>): { yours: number; asked: number; sum: number } {
  const yours = actions.filter((a) => a.needs_you).length;
  const asked = questions.filter((q) => q.state === "yours").length;
  return { yours, asked, sum: yours + asked };
}
