// A kind of work that needs the person's note asks for it before it starts (UI rules: a dialog the person opened puts the
// cursor in its first field). Start stays off until there is a note, so an empty one is never sent.
import { useId, useState } from "react";
import { Heading } from "react-aria-components";
import type { S } from "../lib/api";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { SubmitDisclosure, useDisclosureGate } from "../ui/SubmitDisclosure";
import { useWords } from "../lib/wording";
import { DialogFooter, ModalPanel } from "./ModalPanel";

/** The step before an add-on's kind of work starts: the line saying where it goes and what it may cost (the same one the core's
 * own work shows), and the field for the person's note when the work needs one. */
export function TaskNote(props: {
  label: string;
  /** The add-on's kind of work, and the record it starts on, so the line can say what it would do. */
  task: string;
  about?: S["RecordRef"] | null;
  needsNote: boolean;
  busy?: boolean;
  onStart: (note: string) => void;
  onCancel: () => void;
}) {
  const { t } = useWords();
  const titleId = useId();
  const [note, setNote] = useState("");
  const gate = useDisclosureGate();
  const ready = (!props.needsNote || note.trim().length > 0) && !gate.blocked;
  return (
    <ModalPanel titleId={titleId} onClose={props.onCancel}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) props.onStart(props.needsNote ? note.trim() : "");
        }}
      >
        <Heading slot="title" id={titleId} level={2}>
          {t("task.note.title", { what: props.label })}
        </Heading>
        {props.needsNote ? (
          <FormField label={t("task.note.label")} hint={t("task.note.hint")}>
            {(id) => <textarea id={id} aria-describedby={`${id}-hint`} value={note} onChange={(e) => setNote(e.target.value)} />}
          </FormField>
        ) : (
          <p className="hint">{t("task.start.hint")}</p>
        )}
        <SubmitDisclosure kind="task" task={props.task} record={props.about ?? null} {...gate.bind} />
        <DialogFooter>
          <Button onClick={props.onCancel}>{t("action.cancel")}</Button>
          <Button variant="primary" type="submit" disabled={!ready} reason={gate.reason} loading={props.busy}>
            {t("task.note.start")}
          </Button>
        </DialogFooter>
      </form>
    </ModalPanel>
  );
}
