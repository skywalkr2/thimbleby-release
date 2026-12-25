// What an Undo came to (design 7.6): undone, undone in part, or refused with the reason. Every Undo answers with one of these, or with the
// server's own report of a change taken back (`api.undo`), and the types refuse one that answers anything else, so no Undo can fail
// without the toast saying so. "It has changed since" is said only when that is why.
import { ApiError } from "./api";

export type UndoOutcome =
  | { undo: "done"; answer?: unknown }
  /** Some came back. `left` are those that didn't, for `reason`; `unclear` those nobody knows about, never counted in `left`. `again` takes
   * back what is left; without it the same Undo is offered again. */
  | { undo: "partly"; back: number; left: number; reason: string; unclear?: { n: number; reason: string }; again?: () => Promise<Undone>; key?: string }
  /** Nothing came back. `reason` is in plain words, empty when none is known; `changed` says it was changed since, so trying again can't help;
   * `unsure` that no answer came in time, so it may still finish; `unclear` that it is over and the service gave no clear answer, so nobody
   * knows whether it came back. `key` names the toast this one takes the place of (one that said how far it was). */
  | { undo: "refused"; reason: string; changed?: boolean; unsure?: boolean; unclear?: boolean; key?: string };

/** What the server says of a change taken back: what it put back, and what it left because it can't be. */
export interface UndoReport {
  restored: readonly unknown[];
  kept?: readonly unknown[];
}

export type Undone = UndoOutcome | UndoReport;

/** An Undo whose call answers only when it is done, and fails when it is refused (a setting put back, a record saved as it was). A call
 * that answers with a report or an outcome of its own is refused by the type: what it says must reach the toast. */
export async function undone<T>(call: Promise<T extends UndoOutcome | { restored: readonly unknown[] } ? never : T>): Promise<UndoOutcome> {
  return { undo: "done", answer: await call };
}

const DONE: UndoOutcome = { undo: "done" };

/** The outcome of an Undo's answer. A report that put nothing back and left nothing to say is one that changed since. */
export function outcomeOf(answer: Undone): UndoOutcome {
  if ("undo" in answer) return answer;
  if (!answer.restored.length && !(answer.kept ?? []).length) return { undo: "refused", reason: "", changed: true };
  return { undo: "done", answer };
}

/** The outcome of an Undo that failed: the reason the server gave, or that no answer came in time. */
export function outcomeOfError(err: unknown): UndoOutcome {
  if (!(err instanceof ApiError)) return { undo: "refused", reason: "" };
  if (err.status === 408) return { undo: "refused", reason: "", unsure: true };
  return { undo: "refused", reason: err.detail, changed: err.needs === "look-again" };
}

/** Runs an Undo and says what it came to; it never throws. */
export async function settled(undo: () => Promise<Undone>): Promise<UndoOutcome> {
  try {
    return outcomeOf(await undo());
  } catch (err) {
    return outcomeOfError(err);
  }
}

/** Runs several undos in the order given, each whatever became of the one before, and answers for them together: how many came back and
 * the first reason one didn't. What can be tried again is only the ones that didn't come back. */
export async function undoInOrder(calls: ReadonlyArray<() => Promise<Undone>>): Promise<Undone> {
  const left: Array<() => Promise<Undone>> = [];
  const restored: unknown[] = [];
  const kept: unknown[] = [];
  let first: (UndoOutcome & { undo: "refused" }) | null = null;
  let reason = "";
  const unclear = { n: 0, reason: "" };
  for (const call of calls) {
    const came = await settled(call);
    if (came.undo === "done") {
      const report = came.answer as Partial<UndoReport> | null | undefined;
      if (Array.isArray(report?.restored)) restored.push(...report.restored);
      if (Array.isArray(report?.kept)) kept.push(...report.kept);
      continue;
    }
    left.push(call);
    if (came.undo === "refused" && (came.unsure || came.unclear)) {
      unclear.n += 1;
      unclear.reason ||= came.reason;
    } else reason ||= came.reason;
    if (came.undo === "refused") first ??= came;
  }
  if (!left.length) return restored.length || kept.length ? { restored, kept } : DONE;
  if (first && left.length === calls.length && (!unclear.n || unclear.n === left.length)) return { ...first, reason: reason || unclear.reason };
  return { undo: "partly", back: calls.length - left.length, left: left.length - unclear.n, reason, ...(unclear.n ? { unclear } : {}), again: () => undoInOrder(left) };
}
