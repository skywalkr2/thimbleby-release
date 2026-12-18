// The note box on an action button (design 7.5): the button acts at once, as it always did; its menu's "Add a note"
// opens this short box, and sending the note does the same act with the note on it. The cursor starts in the box,
// Enter sends, Escape closes. A note that couldn't be sent stays in the box.
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useWords } from "../lib/wording";
import { useAddOwnRequest } from "./HandIn";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
export interface NoteSend {
  label: string;
  /** Does the act with the note; an act that didn't go through returns nothing, so the box stays open. */
  run: (note: string) => Promise<unknown> | void;
}

/** One or more acts a note can go with; the first is the main one, and Enter sends it. `initial` and `onNote` keep the words
 * outside the box (a note being written survives the screen being drawn again); `label` and `explain` replace the box's own
 * words; `context` is drawn beside the field (the record and its evidence) and `extra` beside the buttons. */
export function NoteBox(props: {
  sends: NoteSend[];
  onClose: () => void;
  initial?: string;
  onNote?: (note: string) => void;
  label?: string;
  explain?: string;
  context?: ReactNode;
  extra?: ReactNode;
}) {
  const { t } = useWords();
  const id = useId();
  const area = useRef<HTMLTextAreaElement>(null);
  const [note, setNoteState] = useState(props.initial ?? "");
  const setNote = (text: string) => {
    setNoteState(text);
    props.onNote?.(text);
  };
  const [busy, setBusy] = useState(false);
  useEffect(() => area.current?.focus(), []);
  const text = note.trim();

  const send = async (which: NoteSend) => {
    if (!text || busy) return;
    setBusy(true);
    const result = await which.run(text);
    if (result === undefined) setBusy(false);
    else props.onClose();
  };

  const fields = (
    <>
      <label className="hint" htmlFor={id}>
        {props.label ?? t("note.label")}
      </label>
      <textarea
        id={id}
        ref={area}
        className="short"
        value={note}
        aria-describedby={`${id}-hint`}
        onChange={(e) => setNote(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            props.onClose();
          } else if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send(props.sends[0]);
          }
        }}
      />
      <span id={`${id}-hint`} className="hint">
        {props.explain ?? t("note.hint")}
      </span>
      <Actions align="end">
        {props.extra}
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.cancel")}
        </Button>
        {props.sends.map((s, i) => (
          <Button
            key={s.label}
            type={i === 0 ? "submit" : "button"}
            variant={i === 0 ? "primary" : "secondary"}
            disabled={!text || busy}
            onClick={i === 0 ? undefined : () => void send(s)}
          >
            {s.label}
          </Button>
        ))}
      </Actions>
    </>
  );
  return (
    <form
      className="answer-form note-box"
      onSubmit={(e) => {
        e.preventDefault();
        void send(props.sends[0]);
      }}
    >
      {props.context ? (
        <div className="correct-layout">
          <div className="correct-context">{props.context}</div>
          <div className="correct-fields">{fields}</div>
        </div>
      ) : (
        fields
      )}
    </form>
  );
}

/** What a toast says after an act that may have carried a note: when the server queued work from the note, the toast
 * says the assistant will read it, and the work shows in What changed at once. */
export function useNoted(): (message: string, request?: string | null) => string {
  const { t } = useWords();
  const addOwn = useAddOwnRequest();
  return (message, request) => {
    if (!request) return message;
    addOwn(request);
    return t("toast.with_note", { message });
  };
}
