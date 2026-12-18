// The line under an account that says where a read of its older mail stopped and when it carries on (design 6.32): what was kept so
// far and the time the rest continues, in the person's own words. One line per source whose read waits; nothing when none does. Used
// by the Mail step's account row and the account's card on Connections, so both say the same.
import type { S } from "../lib/api";
import { firstReadLines, phaseWords } from "../lib/olderRead";
import { useWords } from "../lib/wording";
import { HoldAction } from "./HoldAction";

type Source = S["WatchSourceView"];

export function OlderReadWaiting(props: { sources: Source[] }) {
  const { t, tn } = useWords();
  // One line per source from its reading phase, the same state Today, setup and the header tell. A source waiting its turn
  // beside a held one says it follows the hold; it never hides it.
  const besideHeld = props.sources.some((s) => s.reading?.phase === "held");
  // Two sources in the same state say the same words (the inbox and the sent mail, both queued): the line is said once, with
  // the sources it holds under it, so a hold that needs the person offers its action for each of them.
  const waiting: { words: string; sources: Source[] }[] = [];
  for (const s of props.sources) {
    if (!s.reading) continue;
    const words = phaseWords(s.label, s.reading, t, tn, besideHeld);
    if (!words) continue;
    const same = waiting.find((w) => w.words === words);
    if (same) same.sources.push(s);
    else waiting.push({ words, sources: [s] });
  }
  // From sign-in on, what each account's first read is doing, said the same for the first account and the second.
  const first = firstReadLines(props.sources, t);
  return (
    <>
      {first.map((words, i) => (
        <p className="hint" key={words} data-first-read={i === 0 ? "taking" : "waiting"} role="status">
          {words}
        </p>
      ))}
      {waiting.map(({ words, sources }) => (
        <div key={sources[0].id} data-older-read={sources[0].id}>
          <p className="hint" role="status">
            {words}
          </p>
          {sources.map((s) =>
            s.reading?.phase === "held" ? <HoldAction key={s.id} why={s.reading.why ?? "blocked"} source={{ id: s.id, label: s.label, item: s.reading.item }} /> : null,
          )}
        </div>
      ))}
    </>
  );
}
