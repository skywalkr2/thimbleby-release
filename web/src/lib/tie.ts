// A calendar entry proposed for a to-do (design 6.32): the person ties the to-do to it, so its date follows the entry, or says
// it isn't the one. Both answer at once with Undo on the toast. Today's line and the to-do's page use the same two answers.
import { api } from "./api";
import { useAct } from "./act";
import { useWords } from "./wording";
import { undone } from "./undo-outcome";

export function useTie(): {
  tie: (action: string, text: string, other: string) => Promise<unknown>;
  notThis: (action: string, text: string, other: string) => Promise<unknown>;
} {
  const { t } = useWords();
  const act = useAct();
  return {
    tie: (action, text, other) =>
      act(
        () => api.tieTodo(action),
        (done) => ({ message: t("queue.tie.done", { text, other }), undo: () => api.undo(done.changeset) }),
      ),
    notThis: (action, text, other) =>
      act(
        () => api.notThisEntry(action),
        (put) => ({ message: t("queue.tie.no_done", { text, other }), undo: () => undone(api.undoNotNowSuggestion(put.signal)) }),
      ),
  };
}

// The people a plain calendar entry's title names, proposed as on it (design 6.32): the person says yes, which records them,
// or that they aren't the ones. Both answer at once with Undo on the toast.
export function useGuests(): {
  confirm: (entry: string, title: string, names: string) => Promise<unknown>;
  notThem: (entry: string, title: string, names: string) => Promise<unknown>;
} {
  const { t } = useWords();
  const act = useAct();
  return {
    confirm: (entry, title, names) =>
      act(
        () => api.confirmGuests(entry),
        (done) => ({ message: t("queue.guests.done", { title, names }), undo: () => api.undo(done.changeset) }),
      ),
    notThem: (entry, title, names) =>
      act(
        () => api.notTheseGuests(entry),
        (put) => ({ message: t("queue.guests.no_done", { title, names }), undo: () => undone(api.undoNotNowSuggestion(put.signal)) }),
      ),
  };
}

// An entry made from an input that looks like a calendar event at the same moment: the person says whether they are the same
// appointment (one entry, with Undo) or different (both stay and may clash). Both answer at once with Undo on the toast.
export function useSame(): {
  same: (entry: string, title: string) => Promise<unknown>;
  different: (entry: string, title: string, other: string) => Promise<unknown>;
} {
  const { t } = useWords();
  const act = useAct();
  return {
    same: (entry, title) =>
      act(
        () => api.sameEntry(entry),
        (done) => ({ message: t("queue.same.done", { title }), undo: () => api.undo(done.changeset) }),
      ),
    different: (entry, title, other) =>
      act(
        () => api.notSameEntry(entry),
        (put) => ({ message: t("queue.same.no_done", { title, other }), undo: () => undone(api.undoNotNowSuggestion(put.signal)) }),
      ),
  };
}
