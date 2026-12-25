// What a drop says about the people who were told (design 7.6): who gets a note, drafted to wait for the person's yes, and who has
// no address on file, so the person tells them themselves. The server's one rule names both, before the press and after it, and
// every place that drops something says it through here.
import type { S } from "./api";
import { revealOrKeep } from "./reveal";
import type { ToastInput } from "./toasts";
import { toHash } from "./views";
import type { useWords } from "./wording";

type Words = Pick<ReturnType<typeof useWords>, "t" | "tn">;
type Notes = S["DropNotesView"] | null | undefined;

/** Whether dropping it drafts at least one note, so the button may say so. */
export const draftsNotes = (notes: Notes): boolean => (notes?.to.length ?? 0) > 0;

/** The sentences on who gets a note and who has no address, before the press or after it; empty when nobody was told. */
export function notesWords(notes: Notes, when: "before" | "after", { t, tn }: Words): string {
  if (!notes) return "";
  return [
    notes.to.length > 0 ? t(`drop_notes.${when}`, { names: notes.to.join(", ") }) : "",
    notes.no_address.length > 0 ? tn("drop_notes.no_address", notes.no_address.length, { names: notes.no_address.join(", ") }) : "",
  ]
    .filter(Boolean)
    .join(" ");
}

/** The toast after a drop: `plain` when nobody was told, else `noted` with what became of the notes, and a button that opens the
 * first one where it waits, in Follow-ups. */
export function dropToast(
  done: { acts: string[]; notes?: Notes },
  plain: string,
  noted: (notes: string) => string,
  words: Words,
): Pick<ToastInput, "message" | "action"> {
  const said = notesWords(done.notes, "after", words);
  const [first] = done.acts;
  return {
    message: said ? noted(said) : plain,
    ...(first ? { action: { label: words.tn("drop_notes.open", done.acts.length), run: () => openNote(first) } } : {}),
  };
}

/** Opens a drafted note in Follow-ups' To send, from wherever the person is. */
function openNote(act: string): void {
  if (!revealOrKeep("act", act)) window.location.hash = toHash("work/followups");
}
