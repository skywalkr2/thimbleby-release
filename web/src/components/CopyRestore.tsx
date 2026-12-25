// Restoring one dated copy from the screen, in one place: the confirmation, the key for an encrypted copy, the call that
// stages the restore, the offer to restart, and the line saying how it went. The Backups page uses it for its own copies
// and for another workspace's, and the setup guide uses it for the copies found in the folder just chosen.
import { type ReactNode, useState } from "react";
import { api, type S } from "../lib/api";
import { dayAndTime } from "../lib/dates";
import { problemText } from "../lib/problem";
import { useRestart } from "../lib/restart";
import { useWrite } from "../lib/write";
import { useWords } from "../lib/wording";
import { restoreFocus } from "./ModalPanel";
import { RestoreDialog } from "./RestoreDialog";

export interface CopyRestore {
  /** The copy's date in words, or a plain "unknown date". */
  whenOf: (iso: string | null | undefined) => string;
  /** Opens the confirmation for a copy; `opener` is where the cursor returns when it closes. */
  ask: (copy: S["BackupCopyView"], opener: HTMLElement | null) => void;
  /** The confirmation, when one is open. */
  dialog: ReactNode;
  /** How the last try or cancel went, in words. */
  note: string;
  setNote: (text: string) => void;
}

export function useCopyRestore(): CopyRestore {
  const { t } = useWords();
  const write = useWrite();
  const restart = useRestart();
  const [restoring, setRestoring] = useState<{ copy: S["BackupCopyView"]; opener: HTMLElement | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [note, setNote] = useState("");
  const whenOf = (iso: string | null | undefined) => (iso ? dayAndTime(iso) : t("backups.restore.when_unknown"));

  const go = async (key: string | null) => {
    if (!restoring) return;
    setBusy(true);
    setProblem("");
    try {
      const staged = await write(() => api.restoreCopy({ path: restoring.copy.path, key }), { also: ["backups", "status"] });
      const opener = restoring.opener;
      setRestoring(null);
      setNote([t("backups.restore.staged", { app: t("app.name") }), staged?.pending?.note].filter(Boolean).join(" "));
      restart.offer();
      restoreFocus(() => opener);
    } catch (err) {
      setProblem(problemText(err, t));
    } finally {
      setBusy(false);
    }
  };

  const dialog = restoring ? (
    <RestoreDialog
      when={whenOf(restoring.copy.made_at)}
      needsKey={restoring.copy.encrypted}
      busy={busy}
      problem={problem}
      onGo={(key) => void go(key)}
      onCancel={() => {
        const opener = restoring.opener;
        setRestoring(null);
        restoreFocus(() => opener);
      }}
    />
  ) : null;

  return {
    whenOf,
    ask: (copy, opener) => {
      setProblem("");
      setRestoring({ copy, opener });
    },
    dialog,
    note,
    setNote,
  };
}
