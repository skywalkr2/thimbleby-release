// Dropping an action that is no longer needed (design 6.8): the row menu's "Drop" asks why (the first field has the
// cursor) and acts at once with Undo. A dropped action is never done or credited, and it leaves every list. When the
// action reached people who have an address, the one button reads "Drop it and draft a note to them": it also drafts a note to
// each, which waits for the person's own approval, and Undo takes the notes and the drop back together. Someone told who has no
// address is named, so the person tells them.
import { useOneEditor } from "../lib/one-editor";
import { useId, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { draftsNotes, dropToast, notesWords } from "../lib/drop-notes";
import { useAct } from "../lib/act";
import { useFailedSaves } from "../lib/toasts";
import { useWords } from "../lib/wording";
import type { MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
/** The row menu's "Drop" entry for an action, and the small form it opens. `onClosed` runs when the form goes, so the row
 * can take focus back. */
export function useDropAction(action: { id: string; drop_notes?: S["DropNotesView"] | null }, onClosed?: () => void): { entry: MenuAction; form: ReactNode } {
  const { t, tn } = useWords();
  const act = useAct();
  const failed = useFailedSaves();
  const id = useId();
  const [asking, setAsking] = useOneEditor(`${action.id}:drop`);
  const [reason, setReason] = useState("");
  const notes = notesWords(action.drop_notes, "before", { t, tn });
  const close = () => {
    setAsking(false);
    setReason("");
    onClosed?.();
  };
  const entry: MenuAction = { id: "drop-action", danger: true, label: t("action.drop"), note: t("action.drop_note"), run: () => setAsking(true) };
  const form = asking ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        const why = reason.trim();
        if (!why) return;
        void act(
          () => api.dropAction(action.id, why),
          (done) => ({
            ...dropToast(done, t("toast.action_dropped"), (said) => t("toast.action_dropped_note", { notes: said }), { t, tn }),
            undo: () => api.undo(done.changeset),
          }),
        ).then((done) => {
          if (!done) return;
          // A save of it that was refused before no longer matters.
          failed.clear(action.id);
          close();
        });
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") close();
      }}
    >
      <label className="hint" htmlFor={id}>
        {t("action.drop_label")}
      </label>
      <input id={id} type="text" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
      {notes && <p className="hint">{t("action.drop_tell_hint", { notes })}</p>}
      <Actions align="end">
        <Button variant="quiet" onClick={close}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!reason.trim()}>
          {t(draftsNotes(action.drop_notes) ? "action.drop_go_tell" : "action.drop_go")}
        </Button>
      </Actions>
    </form>
  ) : null;
  return { entry, form };
}
