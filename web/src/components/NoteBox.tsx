// The note box on an action button (design 7.5): the button acts at once, as it always did; its menu's "Add a note"
// opens this short box, and sending the note does the same act with the note on it. The cursor starts in the box,
// Enter sends, Escape closes. A note that couldn't be sent stays in the box.
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { saidIn, useOwnWords, type Marked, type Said } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { api, type S } from "../lib/api";
import { day } from "../lib/dates";
import { useAddOwnRequest } from "./HandIn";
import { OwnWordsArea } from "./OwnWordsArea";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { undone, type Undone } from "../lib/undo-outcome";
export interface NoteSend {
  label: string;
  /** Does the act with the note (`text` is the box as it reads, for words that are only written over); an act that didn't go through
   * returns nothing, so the box stays open. */
  run: (note: Said & { text: string }) => Promise<unknown> | void;
}

/** One or more acts a note can go with; the first is the main one, and Enter sends it. `initial` and `onNote` keep the words
 * outside the box (a note being written survives the screen being drawn again); `label` and `explain` replace the box's own
 * words; `context` is drawn beside the field (the record and its evidence) and `extra` beside the buttons. */
export function NoteBox(props: {
  sends: NoteSend[];
  onClose: () => void;
  initial?: Marked;
  onNote?: (note: Marked) => void;
  label?: string;
  explain?: string;
  context?: ReactNode;
  extra?: ReactNode;
  /** Whether a paste in it goes as outside content, where it can be the person's own words instead; it always does without this. */
  outside?: (said: Said) => boolean;
}) {
  const { t } = useWords();
  const id = useId();
  const area = useRef<HTMLTextAreaElement>(null);
  const own = useOwnWords(props.initial);
  const change = (next: string, kind?: string) => {
    const box = own.change(next, kind);
    props.onNote?.(box);
    return box;
  };
  const [busy, setBusy] = useState(false);
  useEffect(() => area.current?.focus(), []);
  const text = own.box.text.trim();

  const send = async (which: NoteSend) => {
    if (!text || busy) return;
    setBusy(true);
    const result = await which.run({ ...saidIn(own.box), text });
    if (result === undefined) setBusy(false);
    else props.onClose();
  };

  const fields = (
    <>
      <label className="hint" htmlFor={id}>
        {props.label ?? t("note.label")}
      </label>
      <OwnWordsArea
        id={id}
        ref={area}
        className="short"
        words={{ ...own, change }}
        outside={props.outside}
        aria-describedby={`${id}-hint`}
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
export function useNoted(): (message: string, request?: string | null, questionsClosed?: number, mail?: boolean) => string {
  const { t, tn } = useWords();
  const addOwn = useAddOwnRequest();
  return (said, request, questionsClosed, mail) => {
    const message = questionsClosed ? tn("toast.with_questions_closed", questionsClosed, { message: said }) : said;
    if (!request) return message;
    addOwn(request);
    return t(mail ? "toast.with_mail" : "toast.with_note", { message });
  };
}

/** The toast after the person answered a question. Words that only put it off until a later day say until when, with Undo
 * back to what it was held for before; one about a message says the message is read again with it, with Undo; any other answer says
 * `message`, and that its note will be read when one was handed in. */
export function useAnswered(): (
  question: string,
  done: Pick<S["Noted"], "request" | "held_until" | "held_before"> & { reads_again?: boolean },
  message: string,
) => { message: string; undo?: () => Promise<Undone> } {
  const { t } = useWords();
  const noted = useNoted();
  return (question, done, message) =>
    done.held_until
      ? { message: t("toast.held_for", { date: day(done.held_until) }), undo: () => undone(api.holdQuestion(question, done.held_before ?? null)) }
      : { message: noted(message, done.request, 0, done.reads_again), undo: done.reads_again ? () => undone(api.answerUndo(question)) : undefined };
}
