// Undoing everything one change did: it reverses many records at once, so it is the one undo that asks first. The same question, act
// and words wherever a whole change can be taken back.
import { useId, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { undoMessage } from "../lib/change-words";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DialogFooter, ModalPanel } from "./ModalPanel";

/** Undo of the change `changeset`: `ask` opens the question, whose dialog the caller draws; `now` undoes at once, for a change of
 * one step. */
export function useUndoAll(changeset: string | null | undefined): { ask: () => void; now: () => Promise<S["UndoReport"] | undefined>; dialog: ReactNode } {
  const { t, tn } = useWords();
  const act = useAct();
  const id = useId();
  const [confirming, setConfirming] = useState(false);
  const now = async () =>
    changeset
      ? act(
          () => api.undo(changeset),
          (report) => ({ message: undoMessage(report, t, tn) }),
        )
      : undefined;
  const dialog = confirming ? (
    <ModalPanel titleId={id} onClose={() => setConfirming(false)}>
      <h2 id={id}>{t("changes.undo_all_title")}</h2>
      <p>{t("changes.undo_all_text")}</p>
      <DialogFooter>
        <Button variant="quiet" onClick={() => setConfirming(false)}>
          {t("action.cancel")}
        </Button>
        <Button
          variant="primary"
          onClick={() => {
            setConfirming(false);
            void now();
          }}
        >
          {t("changes.undo_all_go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  ) : null;
  return { ask: () => setConfirming(true), now, dialog };
}
