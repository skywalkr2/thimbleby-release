// What the line for all the endings one message asks for opens (design 7.7): each to-do as the question its own line would ask, with
// its own ticked box, and the words of the message once when they all rest on the same ones. One button closes what is ticked; the
// person's no to the rest goes with it, so nothing waits behind, and one Undo takes it all back.
import { useState } from "react";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { useOneChange } from "../lib/change-details";
import { day } from "../lib/dates";
import { heldTitle, titleWords } from "../lib/queue-words";
import type { QueueLine } from "../lib/today";
import { undoInOrder, undone } from "../lib/undo-outcome";
import { useWords } from "../lib/wording";
import { HeldDecision } from "./HeldDecision";
import { RecordedFrom } from "./RecordedFrom";

interface Ending {
  index: number;
  ask: S["HeldAsk"];
  /** The words it rests on: every message's, when several asked for it. */
  words: string[];
  copies: number;
  why?: string | null;
}

/** What every ending has in common, or undefined when they differ. */
function shared<T extends string>(endings: Ending[], of: (ending: Ending) => T | null | undefined): T | undefined {
  const first = endings[0] && of(endings[0]);
  return first && endings.every((ending) => of(ending) === first) ? first : undefined;
}

const sameWords = (a: Ending, b: Ending) => a.words.join("\n") === b.words.join("\n");

export function EndingsDetail(props: { line: QueueLine }) {
  const { line } = props;
  const { t, tn, has } = useWords();
  const act = useAct();
  const one = useOneChange(line.request);
  const [unticked, setUnticked] = useState<ReadonlySet<number>>(new Set());
  const cs = line.changeset ?? "";
  const endings = (line.parts ?? []).flatMap((part): Ending[] => {
    const ask = part.held;
    if (!ask || part.op == null) return [];
    return [{ index: part.op, ask, words: ask.quotes?.length ? ask.quotes : ask.quote ? [ask.quote] : [], copies: part.copies ?? 0, why: part.waiting }];
  });
  // Those that rest on the same words stand together under them, in the order they came.
  const groups: Ending[][] = [];
  for (const ending of endings) {
    const group = groups.find(([first]) => sameWords(first, ending));
    if (group) group.push(ending);
    else groups.push([ending]);
  }
  const alike = groups.length === 1;
  const words = alike ? endings[0].words : [];
  const kind = shared(endings, (e) => e.ask.ask);
  const close = endings.filter((e) => !unticked.has(e.index)).map((e) => e.index);
  const keep = endings.filter((e) => unticked.has(e.index)).map((e) => e.index);
  const tick = (index: number, on: boolean) =>
    setUnticked((now) => {
      const next = new Set(now);
      if (on) next.delete(index);
      else next.add(index);
      return next;
    });
  const answer = () =>
    void act(
      () => api.answerEndings(cs, { close, keep }),
      (done) => ({
        message: [
          done.closed.length > 0 && tn("queue.endings.closed", done.closed.length),
          done.kept.length > 0 && tn("queue.endings.kept", done.kept.length),
          ...done.left.map((each) => t("queue.endings.left", { item: each.item, reason: each.reason })),
        ]
          .filter(Boolean)
          .join(" "),
        undo: () => undoInOrder([...done.closed.map((i) => () => api.unreleaseOp(cs, i)), ...done.kept.map((i) => () => undone(api.undeclineOp(cs, i)))]),
      }),
      undefined,
      { once: line.key },
    );
  const named = titleWords(line.title, t, has);
  const from = named && one.data?.created_at ? t("queue.held.from_on", { from: named, date: day(one.data.created_at) }) : named;
  const waits = shared(endings, (e) => e.why);
  /** What its own line would also say of it, where the others don't say the same: what its yes does, why it waits, how many messages asked. */
  const more = ({ ask, copies, why }: Ending): string[] => [...(kind ? [] : [t(`queue.held.yes.${ask.ask}`)]), ...(!waits && why ? [why] : []), ...(copies > 1 ? [tn("queue.held.copies", copies)] : [])];
  return (
    <>
      {line.request && <RecordedFrom requests={[line.request]} title={line.title} />}
      <HeldDecision
        label={tn("queue.endings", endings.length)}
        quote={words[0]}
        quotes={words}
        find={endings[0]?.words[0]}
        reporter={shared(endings, (e) => e.ask.reporter)}
        from={from}
        source={one.data?.source ?? null}
        effect={[kind && t(`queue.endings.effect.${kind}`), t("queue.endings.effect.rest")].filter(Boolean).join(" ")}
        why={waits}
        unanswered={t("queue.held.stays")}
        answers={[{ id: "primary", label: close.length > 0 ? tn("queue.endings.close", close.length) : tn("queue.endings.keep_all", keep.length), run: answer, primary: true }]}
        choices={groups.map((group) => {
          const said = alike ? "" : group[0].words.map((quote) => t("queue.held.quote", { quote })).join(" ");
          return (
            <div key={group[0].index}>
              {said && <p className="hint">{said}</p>}
              <ul className="plain-list tick-list" aria-label={said || t("queue.endings.list")}>
                {group.map((ending) => (
                  <li key={ending.index}>
                    <label className="check-line">
                      <input type="checkbox" checked={!unticked.has(ending.index)} onChange={(e) => tick(ending.index, e.target.checked)} />
                      <span>
                        {heldTitle(ending.ask, t)}
                        {more(ending).map((line) => (
                          <span key={line} className="meta">
                            {line}
                          </span>
                        ))}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      />
    </>
  );
}
