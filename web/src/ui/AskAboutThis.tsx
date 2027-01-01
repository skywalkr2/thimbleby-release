// The composer on a record's page (design 7.14): one line, with a send button inside it at the right. The label is for screen
// readers; the words in the box say what to ask. Enter sends and Shift+Enter starts another line, so the box grows with what is
// typed. Its height is set here, in code, so every web view sizes it alike: it opens tall enough for its example (the words
// in it when empty) and for what is typed, up to the CSS `max-height`, and scrolls only beyond that. The help line, when
// there is one, sits under it.
import { useCallback, useId, useRef, type Ref } from "react";
import { useFitHeight } from "../lib/fit-height";
import { useWords } from "../lib/wording";
import { IconButton } from "./IconButton";
import styles from "./AskAboutThis.module.css";

export function AskAboutThis(props: {
  /** What the box is for, said to a screen reader. */
  label: string;
  placeholder?: string;
  hint?: string;
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  busy?: boolean;
  /** True until the line saying where the message goes is shown: nothing is sent before it. */
  blocked?: boolean;
  /** The send button's name. */
  sendLabel: string;
  inputRef?: Ref<HTMLTextAreaElement>;
  /** Files pasted (a picture with no words) or dropped on the box: the screen stages them; nothing is posted here. */
  onFiles?: (files: File[]) => void;
}) {
  const id = useId();
  const { t } = useWords();
  const empty = !props.value.trim();
  const own = useRef<HTMLTextAreaElement | null>(null);
  const given = props.inputRef;
  const setBox = useCallback(
    (el: HTMLTextAreaElement | null) => {
      own.current = el;
      if (typeof given === "function") given(el);
      else if (given) (given as { current: HTMLTextAreaElement | null }).current = el;
    },
    [given],
  );
  useFitHeight(own, props.value, props.placeholder);
  return (
    <form
      className={styles.composer}
      data-composer=""
      onSubmit={(e) => {
        e.preventDefault();
        if (!props.blocked) props.onSend();
      }}
    >
      <label htmlFor={id} className="sr">
        {props.label}
      </label>
      <div className={styles.box}>
        <textarea
          id={id}
          ref={setBox}
          rows={1}
          className={styles.input}
          value={props.value}
          aria-describedby={props.hint ? `${id}-hint` : undefined}
          placeholder={props.placeholder}
          onChange={(e) => props.onChange(e.target.value)}
          onPaste={(e) => {
            // A paste that carries words as well as a picture stays an ordinary paste of text.
            const files = Array.from(e.clipboardData?.files ?? []);
            if (!props.onFiles || files.length === 0 || e.clipboardData.getData("text")) return;
            e.preventDefault();
            props.onFiles(files);
          }}
          onDragOver={props.onFiles ? (e) => e.preventDefault() : undefined}
          onDrop={(e) => {
            const files = Array.from(e.dataTransfer?.files ?? []);
            if (!props.onFiles || files.length === 0) return;
            e.preventDefault();
            props.onFiles(files);
          }}
          onKeyDown={(e) => {
            // Enter sends; Shift+Enter starts a new line.
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (!props.blocked) props.onSend();
            }
          }}
        />
        <IconButton icon="send" label={props.busy ? t("conversation.sending") : props.sendLabel} type="submit" isDisabled={props.busy || empty || props.blocked} variant="secondary" size="sm" tooltip={false} />
      </div>
      {props.hint && (
        <p id={`${id}-hint`} className={styles.hint}>
          {props.hint}
        </p>
      )}
    </form>
  );
}
