// A text box for a note, an answer or a correction, that knows what was typed in it and what was pasted (design 7.5, 12.8): the words
// typed go in as the person's own, what was pasted goes beside them as information, and the box says so as soon as it holds a paste.
import type { ComponentProps } from "react";
import { saidIn, type OwnWords } from "../lib/own-words";
import { useWords } from "../lib/wording";

export function OwnWordsArea({ words, ...rest }: { words: OwnWords } & Omit<ComponentProps<"textarea">, "value" | "onChange">) {
  const { t } = useWords();
  return (
    <>
      <textarea {...rest} value={words.box.text} onChange={(e) => words.change(e.target.value, (e.nativeEvent as InputEvent).inputType)} />
      {saidIn(words.box).pasted && (
        <span className="hint" role="status" data-pasted-hint="">
          {t("note.pasted")}
        </span>
      )}
    </>
  );
}
