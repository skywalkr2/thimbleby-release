// What the person can do to an entry or a rule (design 7.18): each acts at once, says what happened in a toast and can be
// undone from it. The server records the signal for each; Undo goes through the change the act made.
import { useQueryClient } from "@tanstack/react-query";
import { api, type S } from "./api";
import { useAct } from "./act";
import { changedSince, staleWords } from "./opened-version";
import { useWords } from "./wording";
import { refreshKinds } from "./write";

/** The kinds whose screens are every screen that shows what was learned. */
const KNOWN = ["lesson", "rule"] as const;

/** What an act needs of an entry or rule: its id and the version that was read. */
export interface Target {
  id: string;
  version: number;
}

export function useKnowledgeActs() {
  const { t, tn } = useWords();
  const act = useAct();
  const client = useQueryClient();
  // Refused because it changed since the person looked: it is read again and said so, with no Try again that would be refused too.
  const changed = (err: unknown) => {
    if (!changedSince(err)) return undefined;
    void refreshKinds(client, KNOWN).catch(() => undefined);
    return t(staleWords(err, "in_place.changed"));
  };
  const undo = (done: S["Applied"]) => () => api.undo(done.changeset);
  return {
    retire: (item: Target) =>
      act(
        () => api.retireKnowledge(item.id, item.version),
        (done) => ({ message: t("knowledge.toast.retired"), undo: undo(done) }),
        undefined,
        { once: `knowledge:${item.id}:retire`, key: `knowledge:${item.id}`, changed },
      ),
    /** "That's wrong" on something in use: it stops at once everywhere it is shown and is recorded as a correction, with Undo.
     * When it still has guesses on open to-dos (counted after it stopped, so one made meanwhile counts), the toast also offers
     * one step that takes them all back, with its own Undo. */
    wrong: (item: Target) =>
      act(
        async () => {
          const done = await api.wrongKnowledge(item.id, item.version);
          const guesses = await api.knowledgeGuesses(item.id).then((g) => g.count, () => 0);
          return { done, guesses };
        },
        ({ done, guesses }) => ({
          message: t("knowledge.toast.wrong"),
          undo: undo(done),
          action:
            guesses > 0
              ? {
                  label: tn("knowledge.take_back_guesses", guesses),
                  run: () =>
                    act(
                      () => api.takeBackGuesses(item.id),
                      (back) => ({ message: tn("toast.guesses_taken_back", guesses), undo: undo(back) }),
                    ),
                }
              : undefined,
        }),
        undefined,
        { once: `knowledge:${item.id}:wrong`, key: `knowledge:${item.id}`, changed },
      ),
    /** What is right instead of something just taken out: kept at once as the person's own words, with Undo, unless it comes back to be
     * read over first (`why`), which changes nothing and says nothing. The box shows a failure itself. */
    right: (item: { id: string }, words: string, confirmed: boolean, on: { failed: (err: unknown) => void; undone: () => void }) =>
      act(
        () => api.rightKnowledge(item.id, words, confirmed),
        (done) => {
          const made = done.changeset;
          return made ? { message: t("knowledge.toast.right"), undo: () => api.undo(made).finally(on.undone) } : undefined;
        },
        on.failed,
        { once: `knowledge:${item.id}:right`, key: `knowledge:${item.id}` },
      ),
    /** Bring a retired or set-aside entry back into use, or, with `first`, put one that never was in use. */
    reuse: (item: Target, first = false) =>
      act(
        () => api.reuseKnowledge(item.id, item.version),
        (done) => ({ message: t(first ? "knowledge.toast.used" : "knowledge.toast.reused"), undo: undo(done) }),
        undefined,
        { once: `knowledge:${item.id}:reuse`, key: `knowledge:${item.id}`, changed },
      ),
    /** Change where it applies; `everySide` is the person's choice that what was learned on one side reaches them all. A form that stays open on
     * what was picked takes a failure itself (`onError`). */
    narrow: (item: Target, applies_to: S["Scope"], everySide = false, onError?: (err: unknown) => void) =>
      act(
        () => api.narrowKnowledge(item.id, { read_version: item.version, applies_to, ...(everySide ? { every_side: true } : {}) }),
        (done) => ({ message: t("knowledge.toast.narrowed"), undo: undo(done) }),
        onError,
        { once: `knowledge:${item.id}:narrow:${item.version}:${JSON.stringify(applies_to)}`, key: `knowledge:${item.id}`, changed },
      ),
    /** Add a word of the person's own with what it means: active at once, in their words. */
    addTerm: (term: string, meaning: string) =>
      act(
        () => api.addTerm(term, meaning),
        (done) => ({ message: t("knowledge.words.added", { word: term }), undo: undo(done) }),
        undefined,
        { once: `knowledge:add-term:${JSON.stringify([term, meaning])}`, key: "knowledge:add-term" },
      ),
  };
}
