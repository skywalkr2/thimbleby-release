// One fact of a record changed where it is said: the value, and a quiet Change that turns it into its control in place. A box
// saves on Enter (a few lines save with Save), a list saves on the pick, Escape or Cancel puts it back, and the cursor returns to
// Change afterwards. The caller sends only this fact and offers Undo; nothing here writes. Words come from the wording sheet.
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import { Select } from "./Select";
import styles from "./InPlaceField.module.css";

export type InPlaceChoice = { value: string; label: string };

export function InPlaceField(props: {
  /** The fact's name, as its row's label says it: the controls are named for it. */
  label: string;
  /** What the fact reads as now. */
  shown: ReactNode;
  /** Its value as the control holds it. */
  value: string;
  /** A known set of values: a list to pick from, never a box to type in. */
  choices?: InPlaceChoice[];
  /** A few lines of text, saved with Save rather than Enter. */
  long?: boolean;
  /** A fact that can't be left empty (a name). */
  required?: boolean;
  /** Saves the new value; false keeps the control open with what was typed. */
  onSave: (next: string) => Promise<boolean | void> | boolean | void;
  disabled?: boolean;
  /** Opened by a button of the caller's (Rename): the control shows at once, and closing it is the caller's. */
  startOpen?: boolean;
  onClose?: () => void;
  /** The person pressed Change: what they see now is what a save rests on. */
  onOpen?: () => void;
  /** Why the last save was refused, in the server's words: said under the control, which stays open with what was typed. */
  problem?: string;
  /** Said under a required box left empty. */
  emptyText?: string;
}) {
  const { t } = useWords();
  const [open, setOpen] = useState(!!props.startOpen);
  const [draft, setDraft] = useState(props.value);
  // What the control opened on: a value brought in by a later read is not something the person changed.
  const [before, setBefore] = useState(props.value);
  const [saving, setSaving] = useState(false);
  // A refusal is said only for a save made since the control opened.
  const [tried, setTried] = useState(false);
  const change = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const id = useId();
  const back = useRef(false);

  useEffect(() => {
    if (open) field.current?.focus();
    else if (back.current) {
      back.current = false;
      change.current?.focus();
    }
  }, [open]);

  const close = () => {
    if (props.onClose) return props.onClose();
    back.current = true;
    setOpen(false);
  };
  const save = async (next: string) => {
    if (saving) return;
    if (next === (tried ? props.value : before)) return close();
    if (props.required && !next.trim()) return;
    setSaving(true);
    setTried(true);
    try {
      const kept = await props.onSave(next);
      if (kept !== false) close();
    } finally {
      setSaving(false);
    }
  };

  if (!open) {
    return (
      <div className={styles.field} data-in-place="">
        <div className={styles.shown}>{props.shown}</div>
        <Button
          ref={change}
          variant="quiet"
          size="sm"
          className={styles.change}
          disabled={props.disabled}
          aria-label={t("in_place.change_named", { label: props.label })}
          onClick={() => {
            setDraft(props.value);
            setBefore(props.value);
            setTried(false);
            props.onOpen?.();
            setOpen(true);
          }}
        >
          {t("in_place.change")}
        </Button>
      </div>
    );
  }
  const name = props.label;
  return (
    <div className={styles.editing} data-in-place="open" onKeyDown={(e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close();
      }
    }}>
      {props.choices ? (
        <Select aria-label={name} autoFocus value={draft} disabled={saving} onChange={(e) => {
          setDraft(e.target.value);
          void save(e.target.value);
        }}>
          {props.choices.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </Select>
      ) : props.long ? (
        <textarea ref={field} id={id} className={styles.box} aria-label={name} rows={3} value={draft} disabled={saving} onChange={(e) => setDraft(e.target.value)} />
      ) : (
        <input
          ref={field}
          id={id}
          className={styles.box}
          aria-label={name}
          value={draft}
          required={props.required}
          disabled={saving}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void save(draft);
            }
          }}
        />
      )}
      {props.required && !props.choices && !draft.trim() && props.emptyText && (
        <p className="hint" role="status">
          {props.emptyText}
        </p>
      )}
      {tried && props.problem && (
        <p className="problem-note" role="alert">
          {props.problem}
        </p>
      )}
      <div className={styles.acts}>
        {!props.choices && (
          <Button size="sm" variant="primary" disabled={saving || (props.required && !draft.trim())} onClick={() => void save(draft)}>
            {t("in_place.save")}
          </Button>
        )}
        <Button size="sm" variant="quiet" disabled={saving} onClick={close}>
          {t("action.cancel")}
        </Button>
      </div>
    </div>
  );
}
