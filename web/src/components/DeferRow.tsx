// Putting off the chase of something already sent (design 6.10, 7.5): a menu entry on a Waiting row and the small form it opens,
// a list of the days to pick from (`steward.people.snooze_days`, from the server) and the person's own date. It acts at once with
// Undo; the row keeps its sent date and first wait, leaves Waiting and Today, and comes back on the day.
import { useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { PUT_OFF_WRITES, useAct } from "../lib/act";
import { day, localDate } from "../lib/dates";
import { useWords } from "../lib/wording";
import type { MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { DateField } from "../ui/DateField";
import { Actions } from "../ui/Actions";

const OWN = "own";

export function useDefer(
  row: { kind: "question" | "action"; id: string },
  days: S["SnoozeDayView"][],
): { entry: MenuAction; form: ReactNode } {
  const { t, tn } = useWords();
  const act = useAct();
  const [asking, setAsking] = useState(false);
  const [choice, setChoice] = useState(days[0]?.on ?? OWN);
  const [date, setDate] = useState("");
  const tomorrow = (() => {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    return localDate(d);
  })();
  const until = choice === OWN ? date : choice;
  const save = async () => {
    if (!until) return;
    const done = await act(
      () => (row.kind === "question" ? api.deferQuestion(row.id, until) : api.deferAction(row.id, until)),
      (result) => ({
        message: t("toast.deferred", { date: day(until) }),
        undo: () => api.undoNotNowSuggestion(result.signal),
      }),
      undefined,
      PUT_OFF_WRITES,
    );
    if (done) {
      setAsking(false);
      setDate("");
    }
  };
  const entry: MenuAction = { id: "defer", label: t("followups.defer"), run: () => setAsking(true) };
  const form = asking ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") setAsking(false);
      }}
    >
      <label className="hint" htmlFor={`defer-for-${row.id}`}>
        {t("followups.defer_label")}
      </label>
      <Select id={`defer-for-${row.id}`} autoFocus value={choice} onChange={(e) => setChoice(e.target.value)}>
        {days.map((d) => (
          <option key={d.on} value={d.on}>
            {tn("followups.defer_days", d.days, { date: day(d.on) })}
          </option>
        ))}
        <option value={OWN}>{t("followups.defer_own")}</option>
      </Select>
      {choice === OWN && (
        <>
          <label className="hint" htmlFor={`defer-date-${row.id}`}>
            {t("followups.defer_date")}
          </label>
          <DateField id={`defer-date-${row.id}`} min={tomorrow} value={date} onChange={(e) => setDate(e.target.value)} />
        </>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={() => setAsking(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!until}>
          {t("followups.defer_save")}
        </Button>
      </Actions>
    </form>
  ) : null;
  return { entry, form };
}
