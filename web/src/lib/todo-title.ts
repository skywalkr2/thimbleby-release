// The day or the repeat said at the end of a to-do's title ("by Friday", "every 1st"): where it starts and what it means is the
// server's one reading (`engine/todo_title.py`), asked once typing pauses. This side holds no list of forms of its own.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type S } from "./api";

export type TitleReading = S["TodoTitleView"];

/** How long typing pauses before the title is read, and how long Enter gives an answer still on its way: past that the words are
 * saved as typed, which loses nothing, since the day is still in them. */
const PAUSE = 200;
const ON_ENTER = 800;

/** What the title typed so far says of its day (`reading`: null while nothing is known yet), and `ask`, which gives that reading
 * at once when it is known, else as soon as it comes, or null when it is slow or doesn't come. */
export function useTitleReading(text: string): { reading: TitleReading | null; ask: () => Promise<TitleReading | null> } {
  const typed = text.trim();
  const [found, setFound] = useState<{ asked: string; view: TitleReading } | null>(null);
  // One request for one text, whoever asks for it.
  const sent = useRef<{ asked: string; answer: Promise<TitleReading | null> } | null>(null);
  const request = useCallback((words: string) => {
    if (sent.current?.asked !== words) sent.current = { asked: words, answer: api.readTodoTitle({ text: words }).catch(() => null) };
    return sent.current.answer;
  }, []);
  useEffect(() => {
    if (!typed) return;
    let current = true;
    const timer = setTimeout(() => {
      void request(typed).then((view) => {
        if (current && view) setFound({ asked: typed, view });
        // An answer that didn't come is asked for again the next time.
        if (!view && sent.current?.asked === typed) sent.current = null;
      });
    }, PAUSE);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [typed, request]);
  const reading = typed && found?.asked === typed ? found.view : null;
  const ask = useCallback(async () => {
    if (!typed) return null;
    if (reading) return reading;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<null>((resolve) => (timer = setTimeout(() => resolve(null), ON_ENTER)));
    const answer = await Promise.race([request(typed), late]);
    clearTimeout(timer);
    return answer;
  }, [typed, reading, request]);
  return { reading, ask };
}
