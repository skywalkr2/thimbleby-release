// The backup key the app has just made, shown once for the person to copy: the key in a box that selects itself with Copy
// beside it, and one button to say it is saved. Used where the key is made on Settings and on the backup step of setup, so the two
// say the same words and nothing but the person's own yes lets the screen go on.
import { useId } from "react";
import { copyPlain } from "../lib/copy";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";

export function MadeKey(props: {
  /** The key itself: held in the caller's state only, never stored. */
  value: string;
  /** The person says they have it. */
  onDone: () => void;
  /** The words of the button that says so, when not the Settings one. */
  doneLabel?: string;
  /** Words under the key, when not the Settings ones. */
  hint?: string;
  busy?: boolean;
  /** Leaves out the done button: the screen's own Continue says it. */
  noDone?: boolean;
}) {
  const { t } = useWords();
  const { push } = useToasts();
  const base = useId();
  const copy = async () => {
    // A key is copied as plain text only.
    const blocked = (await copyPlain(props.value)) === "blocked";
    push({ message: t(blocked ? "toast.copy_blocked" : "backup_key.copied"), tone: blocked ? "warn" : undefined });
  };
  return (
    <div className="made-key" role="group" aria-labelledby={`${base}-title`} data-made-key="">
      <p className="what" id={`${base}-title`}>
        {t("backup_key.made_title")}
      </p>
      <div className="made-key-line">
        <input type="text" readOnly value={props.value} aria-labelledby={`${base}-title`} onFocus={(e) => e.currentTarget.select()} />
        <Button onClick={() => void copy()}>{t("backup_key.copy")}</Button>
      </div>
      <p className="hint">{props.hint ?? t("backup_key.made_hint")}</p>
      {!props.noDone && (
        <Actions align="end">
          <Button variant="primary" size="sm" loading={props.busy} onClick={props.onDone}>
            {props.doneLabel ?? t("backup_key.done")}
          </Button>
        </Actions>
      )}
    </div>
  );
}
