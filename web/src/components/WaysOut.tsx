// How a line of Today is put away beyond the buttons of its own kind (design 7.7, "Every line has a way out"): Not now, which
// brings it back by itself; for a renewal, an expiry, a warranty or a bill, It's done, Remind me later (each choice with the day it
// returns) and I don't need this (a payment, which nobody has to make, has Got it on its row in place of It's done); and for a name nobody could place, leaving it as it is written. The engine says which of them a
// line has (`ways`). Each acts at once, says what it did and has Undo.
import { api, type S } from "../lib/api";
import { PUT_OFF_WRITES, useAct } from "../lib/act";
import { day } from "../lib/dates";
import type { QueueLine } from "../lib/today";
import { undone } from "../lib/undo-outcome";
import { useWords } from "../lib/wording";
import type { MenuGroup } from "../ui/MenuButton";
import type { MenuAction } from "./RowMenu";

type Way = NonNullable<S["QueueLineView"]["ways"]>[number];
export const hasWay = (line: QueueLine, way: Way): boolean => (line.ways ?? []).includes(way);

/** Leave a name as it is written: nobody is added, and what waited on it goes on without them where it can. */
export function useLeaveName(): (question: string, name: string) => void {
  const { t } = useWords();
  const act = useAct();
  return (question, name) =>
    void act(
      () => api.answer(question, { leave: true }),
      () => ({ message: t("toast.name_left", { name }), undo: () => undone(api.answerUndo(question)) }),
      undefined,
      { once: `answer:${question}`, settle: true },
    );
}

/** `gotIt` is the one button of a payment's line: it was read, nobody has to do anything, and it goes. It is the same thing as
 * It's done, so the menu doesn't offer that beside it. */
export function useWaysOut(line: QueueLine): { gotIt: { label: string; run: () => void } | null; menu: MenuAction[]; groups: MenuGroup[] } {
  const { t, tn } = useWords();
  const act = useAct();
  const leaveName = useLeaveName();
  const putAway = (how: S["DateReminderIn"]["how"], message: string) =>
    void act(
      () => api.putDateReminderAway(line.key, how),
      (done) => ({ message, undo: () => undone(api.undoNotNowSuggestion(done.signal)) }),
      undefined,
      { key: line.key },
    );
  const later = (until: string) =>
    void act(
      () => api.notNowSuggestion(line.key, until),
      (put) => ({ message: t("queue.backup.not_now_back", { day: day(until) }), undo: () => undone(api.undoNotNowSuggestion(put.signal)) }),
      undefined,
      PUT_OFF_WRITES,
    );
  const menu: MenuAction[] = [];
  const question = line.question;
  if (hasWay(line, "leave_name") && question) menu.push({ id: "leave-name", label: t("ask.leave_name"), run: () => leaveName(question, line.text ?? "") });
  const gotIt = line.state === "bill" && hasWay(line, "done") ? { label: t("queue.dated.got_it"), run: () => putAway("done", t("queue.dated.got_it_toast")) } : null;
  if (hasWay(line, "done") && !gotIt) menu.push({ id: "done", label: t("queue.dated.done"), run: () => putAway("done", t("queue.dated.done_toast")) });
  if (hasWay(line, "not_needed")) menu.push({ id: "not-needed", label: t("queue.dated.not_needed"), run: () => putAway("not_needed", t("queue.dated.not_needed_toast")) });
  const days = hasWay(line, "done") ? (line.snooze_days ?? []) : [];
  const groups: MenuGroup[] =
    days.length > 0
      ? [
          {
            id: "later",
            title: t("queue.dated.later"),
            entries: days.map((choice) => ({ id: `later-${choice.days}`, label: tn("queue.quiet.snooze_days", choice.days, { date: day(choice.on) }), run: () => later(choice.on) })),
          },
        ]
      : [];
  return { gotIt, menu, groups };
}
