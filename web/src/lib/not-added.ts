import type { S } from "./api";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** Why something the assistant found couldn't be added, in the person's words; nothing for a step that was not refused. */
export function notAddedWords(why: S["NotAddedView"] | null | undefined, t: T): string | null {
  if (!why) return null;
  return why.said ?? t(`queue.not_added.${why.why}`);
}

/** Whether a change did something that Undo would take back: an answer to a question changed nothing. */
export const didSomething = (ops: Pick<S["OpView"], "op" | "status">[]) => ops.some((o) => o.status === "applied" && o.op !== "answer");
