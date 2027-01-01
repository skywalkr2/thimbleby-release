// The choices of a promise that is past its date with nothing heard since (design 6.33, 7.7). The one that fits comes
// first: Followed up for a promise someone else owes (a nudge: it stays open), New date when that someone is a person
// the user reports to (waited on, never chased), Done for the person's own; the others are in the row's menu: New date,
// Done, Drop. Each is the action's own route, so each records what it always did. A to-do that is for today has the same choices as
// the person's own promise.
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { type Said } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { useDoneEntry } from "./DoneWays";
import { useDropAction } from "./DropAction";
import { NoteBox, useNoted } from "./NoteBox";
import { NewPromiseDate } from "./PromiseWhy";
import type { MenuAction } from "./RowMenu";
import { undone } from "../lib/undo-outcome";

type Line = S["QueueLineView"];

export interface PromiseChoices {
  /** `done`: the press marks the to-do done, so its button says what that means. */
  primary: { label: string; run: () => void; done?: boolean } | null;
  menu: MenuAction[];
  /** The form a choice opened (a new date, a reason for dropping), shown under the row. */
  form: ReactNode;
}

/** Whether a line is about one late to-do of the person's own, which then has that to-do's own choices and opens it. */
export const oneLate = (line: Line): boolean => line.kind === "overdue" && line.count === 1 && !!line.subject && (line.actions ?? []).length === 1;

/** The to-do a line is about when the line offers a to-do's own choices: a promise, one that is for today, or the one that is late. */
const todoOf = (line: Line): string => (line.kind === "promise" || oneLate(line) || (line.kind === "todo_now" && !(line.parts ?? []).length) ? ((line.actions ?? [])[0] ?? "") : "");

/** The choices for a promise line and for a to-do that is for today or late; for any other kind of line it holds nothing. The hook is always called, so a row can
 * be any kind. `onClosed` runs when a form goes, so the row can take the cursor back. */
export function usePromiseChoices(line: Line, onClosed?: () => void): PromiseChoices {
  const { t } = useWords();
  const act = useAct();
  const noted = useNoted();
  const [dating, setDating] = useState(false);
  const [noting, setNoting] = useState(false);
  const action = todoOf(line);
  const drop = useDropAction({ id: action, drop_notes: line.drop_notes }, onClosed);
  const doneEntry = useDoneEntry();
  const found = useQuery({ queryKey: ["promise", action], queryFn: () => api.promise(action), enabled: dating && !!action });
  if (!action) return { primary: null, menu: [], form: null };

  // On a to-do for today `person` is who says it can't wait, not somebody to chase.
  const person = line.kind === "promise" ? (line.person ?? null) : null;
  const first = (line.person_name ?? "").split(/\s+/)[0] ?? "";
  const done = (note?: Said) =>
    act(
      () => api.actionStatus(action, "done", note),
      (result) => ({
        message: noted(t("toast.action_done"), result.request, result.questions_closed),
        undo: () => undone(api.actionStatus(action, "open")),
      }),
      undefined,
      { once: `followed-up:${action}`, settle: true },
    );
  const followedUp = (note?: Said) =>
    act(
      () => api.followedUp(person ?? "", action, note),
      (result) => ({
        message: noted(t("toast.followed_up", { name: first }), result.request),
        undo: () => undone(api.unfollow(person ?? "", action, { on: result.on, previous_told: result.previous_told })),
      }),
undefined,
      { once: `followed-up:${action}`, settle: true },
    );
  const close = () => {
    setDating(false);
    onClosed?.();
  };
  const newDate: MenuAction = { id: "new-date", label: t("queue.promise.new_date"), run: () => setDating(true) };
  const finish = doneEntry(() => void done(), t("queue.promise.done"));
  const note: MenuAction = { id: "note", label: t("note.add"), run: () => setNoting(true) };
  // A note can go with either act a chase offers; the line's own act comes first, so Enter sends that one.
  const chased = !!person && line.stance !== "report_to";
  const sends = chased
    ? [
        { label: t("followups.followed_up"), run: followedUp },
        { label: t("queue.promise.done"), run: done },
      ]
    : [{ label: t("queue.promise.done"), run: done }];
  const showDate = dating && !!found.data;
  const form =
    showDate || drop.form || noting ? (
    <>
      {noting && (
        <NoteBox
          sends={sends}
          onClose={() => {
            setNoting(false);
            onClosed?.();
          }}
        />
      )}
      {showDate && found.data && (
        <NewPromiseDate label={t("promise.new_date")} view={found.data} onClose={close} />
      )}
      {drop.form}
    </>
    ) : null;
  // Someone the person reports to is waited on, not chased: no Followed up, a new date first.
  if (person && line.stance === "report_to") return { primary: { label: t("queue.promise.new_date"), run: () => setDating(true) }, menu: [finish, note, drop.entry], form };
  return person
    ? { primary: { label: t("followups.followed_up"), run: () => void followedUp() }, menu: [newDate, finish, note, drop.entry], form }
    : { primary: { label: t("queue.promise.done"), run: () => void done(), done: true }, menu: [newDate, note, drop.entry], form };
}
