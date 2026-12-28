// A text box for a note, an answer or a correction, that knows what was typed in it and what was pasted (design 7.5, 12.8): the words
// typed go in as the person's own, what was pasted goes beside them as information, and the box says so as soon as it holds a paste.
// A box where pasted words can be the person's own as well says which are not (`outside`), and only those get the line.
import type { ComponentProps } from "react";
import { saidIn, type OwnWords, type Said } from "../lib/own-words";
import { useWords } from "../lib/wording";

export function OwnWordsArea({ words, outside, ...rest }: { words: OwnWords; outside?: (said: Said) => boolean } & Omit<ComponentProps<"textarea">, "value" | "onChange">) {
  const { t } = useWords();
  const said = saidIn(words.box);
  return (
    <>
      <textarea {...rest} value={words.box.text} onChange={(e) => words.change(e.target.value, (e.nativeEvent as InputEvent).inputType)} />
      {said.pasted && (outside?.(said) ?? true) && (
        <span className="hint" role="status" data-pasted-hint="">
          {t("note.pasted")}
        </span>
      )}
    </>
  );
}
