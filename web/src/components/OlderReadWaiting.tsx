// The line under an account that says where a read of its older mail stopped and when it carries on (design 6.32): what was kept so
// far and the time the rest continues, in the person's own words. One line per source whose read waits; nothing when none does. Used
// by the Mail step's account row and the account's card on Connections, so both say the same. Each source whose older mail is being
// read or waits to carry on offers "Stop reading older mail": it acts at once, keeps what was read, and its toast has Undo.
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { firstReadLines, phaseWords } from "../lib/olderRead";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { HoldAction } from "./HoldAction";
import { undone } from "../lib/undo-outcome";

type Source = S["WatchSourceView"];

export function OlderReadWaiting(props: { sources: Source[]; /** A page that says the restart once for every account leaves it out of each one. */ leaveRestart?: boolean }) {
  const { t, tn } = useWords();
  // One line per source from its reading phase, the same state Today, setup and the header tell. A source waiting its turn
  // beside a held one says it follows the hold; it never hides it.
  const besideHeld = props.sources.some((s) => s.reading?.phase === "held");
  // Two sources in the same state say the same words (the inbox and the sent mail, both queued): the line is said once, with
  // the sources it holds under it, so a hold that needs the person offers its action for each of them.
  const waiting: { words: string; sources: Source[] }[] = [];
  for (const s of props.sources) {
    if (!s.reading) continue;
    if (props.leaveRestart && s.reading.phase === "held" && s.reading.why === "restart") continue;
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
          {sources.map((s) => (s.older_read ? <StopOlderRead key={`stop-${s.id}`} source={s} /> : null))}
        </div>
      ))}
    </>
  );
}

/** "Stop reading older mail" for one source: the read of its older mail and the requests it queued that have not started stop at
 * once; what was read stays. The toast's Undo sets it going again where it was. */
function StopOlderRead({ source }: { source: Source }) {
  const { t } = useWords();
  const act = useAct();
  const name = { source: source.label };
  return (
    <Button
      size="sm"
      variant="secondary"
      data-stop-older={source.id}
      aria-label={t("read.stop_older.named", name)}
      onClick={() =>
        void act(
          () => api.stopOlderRead(source.id),
          (done) =>
            done.stopped
              ? { message: t("read.stop_older.done", name), key: `stop-older:${source.id}`, undo: () => undone(api.undoStopOlderRead(source.id)) }
              : { message: t("read.stop_older.nothing", name) },
          undefined,
          { also: ["watch", "status", "today", "setup"] },
        )
      }
    >
      {t("read.stop_older")}
    </Button>
  );
}
