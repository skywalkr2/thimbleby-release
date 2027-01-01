// The answers to a held item, one set for every place that asks it: Today's line and the card of the change (the inspector)
// use these, so the words and the signals are the same wherever the person answers (design 7.6). The first answer applies
// the held change; the other leaves things as they were and records one correction the assistant learns from; each says
// what it did in a toast with Undo.
import { useState } from "react";
import { api, type S } from "./api";
import { useAct } from "./act";
import { endingWho, heldAnswers, heldOrganizationAnswers, heldTitle } from "./queue-words";
import { draftsNotes, dropToast } from "./drop-notes";
import type { Said } from "./own-words";
import { useWords } from "./wording";
import { useNoted } from "../components/NoteBox";
import { undoInOrder, undone } from "./undo-outcome";

export interface HeldAnswers {
  title: string;
  primary: { label: string; run: () => void };
  /** The second visible button; the words that only said "closed" have three answers, so the others sit in the menu. */
  other?: { label: string; run: () => void };
  /** The answers that are not beside the first: "No longer needed" and "Not yet" for the words that only said "closed". */
  menu: Array<{ id: string; label: string; run: () => void }>;
  noting: boolean;
  closeNote: () => void;
  declineWithNote: (note: Said) => Promise<S["Noted"] | undefined>;
  /** For a rule that contradicts one in force: "Narrow the new one", which opens the new rule's target for the person to limit
   * (only where the screen has room for the form), and what saving or leaving it does. */
  narrow?: { label: string; run: () => void };
  narrowing: boolean;
  saveNarrow: (scope: S["Scope"]) => void;
  closeNarrow: () => void;
  /** For a rule asked about beside what the person typed: "Change", which opens the rule's words to write over, and what
   * saving or leaving them does. */
  reword?: { label: string; run: () => void };
  rewording: boolean;
  saveWords: (text: string) => void;
  closeWords: () => void;
}

/** What a yes did, for the steps "Done" would misstate: a canceled visit is called off, never done. */
const DONE_AS: Record<string, string> = {
  event_cancel: "queue.held.done.event_cancel",
  event_move: "queue.held.done.event_move",
};

export function useHeldAnswers(changeset: string, index: number, held: S["HeldAsk"] | null | undefined, onClosed?: () => void): HeldAnswers | null {
  const { t, tn } = useWords();
  const act = useAct();
  const noted = useNoted();
  const [noting, setNoting] = useState(false);
  const [narrowing, setNarrowing] = useState(false);
  const [rewording, setRewording] = useState(false);
  if (!held) return null;
  const cs = changeset;
  const words = heldAnswers(held, t);
  // One answer to one held question: a second press while the first is out is ignored.
  const once = { once: `held:${cs}:${index}` };
  const declineWithNote = (note?: Said) =>
    act(
      () => api.declineOp(cs, index, note),
      (done) => ({
        message: noted(t("queue.held.kept", { what: held.item }), done.request),
        undo: () => undone(api.undeclineOp(cs, index)),
      }),
      undefined,
      once,
    );
  const release = (organization?: string) =>
    void act(
      () => api.release(cs, index, undefined, organization),
      () => ({
        message: t(organization ? "queue.held.done.organization_same" : (DONE_AS[held.step ?? ""] ?? "queue.held.done"), { what: held.item }),
        undo: () => api.unreleaseOp(cs, index),
      }),
      undefined,
      once,
    );
  const decline = () => void declineWithNote();
  const closeNote = () => {
    setNoting(false);
    onClosed?.();
  };
  const closeNarrow = () => {
    setNarrowing(false);
    onClosed?.();
  };
  const closeWords = () => {
    setRewording(false);
    onClosed?.();
  };
  const asIs = { rewording: false, saveWords: () => undefined, closeWords };
  const none = { narrowing: false, saveNarrow: () => undefined, closeNarrow, ...asIs };
  if (held.ask === "typed_rule") {
    // The rule as shown, or as the person writes it: saved as theirs either way, with Undo putting the question back.
    const save = (text?: string) =>
      void act(
        () => api.release(cs, index, undefined, undefined, text),
        () => ({ message: t("queue.held.done.typed_rule", { what: text ?? held.item }), undo: () => api.unreleaseOp(cs, index) }),
        undefined,
        { ...once, kinds: ["changeset", "rule", "request"] },
      );
    return {
      title: heldTitle(held, t),
      primary: { label: words.primary, run: () => save() },
      other: { label: words.other, run: decline },
      menu: [],
      noting: false,
      closeNote,
      declineWithNote,
      ...none,
      reword: { label: t("queue.held.a.typed_rule_change"), run: () => setRewording(true) },
      rewording,
      saveWords: (text) => {
        setRewording(false);
        save(text);
      },
    };
  }
  if (held.ask === "contradiction") {
    // Which rule wins. The new one retires the old in a change of its own, so Undo takes both back; keeping both is the
    // plain answer, optionally with the new rule limited first.
    const answer = (choice: "new" | "both", scope?: S["Scope"]) =>
      void act(
        () => api.ruleAnswer(cs, index, choice, scope),
        (done) => ({
          message: t(choice === "new" ? "queue.held.done.rule_new" : "queue.held.done.rule_both", { what: held.item }),
          undo: () => undoInOrder([() => api.unreleaseOp(cs, index), ...(done.retired ? [() => api.undo(done.retired!)] : [])]),
        }),
        undefined,
        { ...once, kinds: ["changeset", "rule", "request"] },
      );
    return {
      title: heldTitle(held, t),
      primary: { label: words.primary, run: () => answer("new") },
      other: { label: words.other, run: decline },
      menu: [{ id: "both", label: t("queue.held.a.rule_both"), run: () => answer("both") }],
      noting: false,
      closeNote,
      declineWithNote,
      narrow: { label: t("queue.held.a.rule_narrow"), run: () => setNarrowing(true) },
      narrowing,
      saveNarrow: (scope) => {
        setNarrowing(false);
        answer("both", scope);
      },
      closeNarrow,
      ...asIs,
    };
  }
  if (held.ask === "project_side") {
    // Each side it could go on is an answer, and the pick is the yes: it is never added on a guess.
    const [first, second, ...rest] = (held.choices ?? []).map((side) => ({
      id: `side-${side.id}`,
      label: t("queue.held.a.project_side", { side: side.name }),
      run: () =>
        void act(
          () => api.release(cs, index, undefined, undefined, undefined, side.id),
          () => ({ message: t("queue.held.done.project_side", { what: held.item, side: side.name }), undo: () => api.unreleaseOp(cs, index) }),
          undefined,
          { ...once, settle: true, kinds: ["changeset", "project", "request"] },
        ),
    }));
    const not = { id: "not", label: words.other, run: decline };
    return {
      title: heldTitle(held, t),
      primary: first ?? not,
      other: second,
      menu: [...rest, ...(first ? [not] : [])],
      noting: false,
      closeNote,
      declineWithNote,
      ...none,
    };
  }
  if (held.ask === "organization") {
    // Another organization is the plain yes; naming one already kept links it. No answer is typed.
    return {
      title: heldTitle(held, t),
      primary: { label: words.primary, run: () => release() },
      menu: heldOrganizationAnswers(held, t).map((a) => ({ id: `same-${a.id}`, label: a.label, run: () => release(a.id) })),
      noting: false,
      closeNote,
      declineWithNote,
      ...none,
    };
  }
  if (held.ask === "ending") {
    const answer = (ending: "done" | "called_off") =>
      void act(
        () => api.endingAnswer(cs, index, ending),
        (done) => ({
          ...dropToast(
            done,
            t(ending === "done" ? "queue.held.ending_done" : "queue.held.ending_off", { what: held.item, who: endingWho(held, t) }),
            (notes) => t("queue.held.ending_off_note", { what: held.item, notes }),
            { t, tn },
          ),
          undo: () => api.unreleaseOp(cs, index),
        }),
        undefined,
        once,
      );
    return {
      title: heldTitle(held, t),
      primary: { label: words.primary, run: () => answer("done") },
      menu: [
        { id: "called-off", label: t(draftsNotes(held.drop_notes) ? "queue.held.e.ending_off_tell" : "queue.held.e.ending_off"), run: () => answer("called_off") },
        { id: "not-yet", label: words.other, run: decline },
      ],
      noting: false,
      closeNote,
      declineWithNote,
      ...none,
    };
  }
  // A drop of a to-do that reached people is one answer, "Drop it and draft a note to them": it drops the to-do and drafts a
  // note to each person told who has an address, which waits for the person's yes. With nobody told it is just "Drop it".
  const reached = held.ask === "drop" && !!held.drop_notes;
  const dropAndTell = () =>
    void act(
      () => api.releaseWithNote(cs, index),
      (done) => ({
        ...dropToast(done, t("queue.held.done", { what: held.item }), (notes) => t("queue.held.done_note", { what: held.item, notes }), { t, tn }),
        undo: () => api.unreleaseOp(cs, index),
      }),
      undefined,
      once,
    );
  return {
    title: heldTitle(held, t),
    primary: { label: words.primary, run: reached ? dropAndTell : () => release() },
    other: { label: words.other, run: decline },
    menu:
      held.ask === "close" || held.ask === "part"
        ? [{ id: "note", label: t("note.add"), run: () => setNoting(true) }]
        : [],
    noting: noting && (held.ask === "close" || held.ask === "part"),
    closeNote,
    declineWithNote,
    ...none,
  };
}
