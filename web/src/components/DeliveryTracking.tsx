// A delivery with no tracking number says so, with the way to add one right beside it: one field, paste, Enter, saved at
// once with Undo (a data edit the person makes, which the assistant learns from). The carrier is worked out from the number
// by the server when it can be, and the day is then read from the carrier's page as for any delivery with a number.
import { useId, useState } from "react";
import type { S } from "../lib/api";
import { pastedNumber } from "../lib/deliveries";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { useSave } from "./EntryDetailsEditor";
import styles from "./DeliveryTracking.module.css";

type Record_ = S["GenericRecordView"];

export function AddTracking(props: { record: Record_ }) {
  const { t } = useWords();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const { save, saving, open: opened, note } = useSave(props.record, () => setOpen(false));
  const number = pastedNumber(value);
  const delivery = (props.record.fields.delivery ?? {}) as Record<string, unknown>;
  const submit = () => {
    if (!number) return;
    void save({ delivery: { ...delivery, tracking: number } }, t("record.delivery.tracking_saved"));
  };
  return (
    <div>
      <div className={styles.line}>
        <span>{t("record.delivery.no_tracking")}</span>
        {!open && (
          <Button variant="quiet" size="sm" icon="plus" onClick={() => {
            opened();
            setOpen(true);
          }}>
            {t("record.delivery.add_tracking")}
          </Button>
        )}
      </div>
      {open && (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <FormField id={`${id}-number`} label={t("record.delivery.tracking_label")} className={styles.field}>
            <input id={`${id}-number`} type="text" autoFocus autoComplete="off" spellCheck={false} value={value} onChange={(e) => setValue(e.target.value)} />
          </FormField>
          <Button variant="primary" type="submit" disabled={!number || saving} reason={!number ? t("record.delivery.tracking_why_empty") : undefined}>
            {t("record.delivery.tracking_save")}
          </Button>
          <Button variant="quiet" onClick={() => setOpen(false)}>
            {t("action.cancel")}
          </Button>
        </form>
      )}
      {note}
    </div>
  );
}
