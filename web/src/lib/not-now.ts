// "Not now" on a suggestion line (design 6.32, the attention budget): the line stays off until something about it changes,
// with Undo on the toast. A question (a step that waits for a yes, who something is from, whether two entries are one person) has it too: it comes back by itself
// on the day the toast says. What is due is never put off here.
import { api } from "./api";
import { useAct } from "./act";
import { useWords } from "./wording";
import { undone } from "./undo-outcome";

/** The kinds of Today line that are suggestions, which the engine may hold back for the brief. */
export const SUGGESTION_KINDS: ReadonlySet<string> = new Set(["escalate", "stale", "unfiled", "learned", "catch_up", "area", "pattern"]);

/** The kinds of Today line that ask the person something and that Not now takes off Today for some days. */
const QUESTION_KINDS: ReadonlySet<string> = new Set(["held", "endings", "whose", "same_person"]);

/** Whether a line asks the person something they can put off. */
export const isQuestion = (line: { kind: string }): boolean => QUESTION_KINDS.has(line.kind);

export function useNotNow(): (key: string, message?: string | ((put: { until?: string | null }) => string)) => void {
  const { t } = useWords();
  const act = useAct();
  return (key, message) => {
    void act(
      () => api.notNowSuggestion(key),
      (put) => ({ message: (typeof message === "function" ? message(put) : message) ?? t("queue.notnow.done"), undo: () => undone(api.undoNotNowSuggestion(put.signal)) }),
    );
  };
}
