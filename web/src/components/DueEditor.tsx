// A to-do's day changed where it is shown (design 7.5): one date box that takes typed words ("Friday") and shows a calendar, and
// saves the moment a whole day is picked or read, with Undo on the toast. A row of the to-dos list and the to-do's own page use it.
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { day } from "../lib/dates";
import { useOpenedVersion } from "../lib/opened-version";
import { plainTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { DateField } from "../ui/DateField";

/** A day typed or picked in full: four digits for the year, so a year half typed is never saved. */
const FULL_DAY = /^(19|2\d)\d\d-\d\d-\d\d$/;

export function DueEditor(props: { action: { id: string; text: string; due?: string | null; version: number }; onClose: () => void; className?: string }) {
  const { t } = useWords();
  const act = useAct();
  const a = props.action;
  const opened = useOpenedVersion(a.version, "action");
  const readWords = (text: string) =>
    api
      .checkTodoDay({ words: text })
      .then((view) => (view.status === "ok" && view.day ? view.day : null))
      .catch(() => null);
  const pick = (picked: string) => {
    if (!FULL_DAY.test(picked) || picked === a.due) return;
    props.onClose();
    void act(
      () => api.editRecord({ kind: "action", id: a.id, fields: { due: picked, due_words: null, due_check: false }, read_version: opened.version }),
      (result) => ({ message: t("open.chip.due_saved", { text: plainTitle(a.text), date: day(picked) }), undo: () => api.undo(result.changeset) }),
      undefined,
      { once: `due-chip:${a.id}:${picked}`, key: `todo:${a.id}`, changed: opened.changed },
    );
  };
  return (
    <div className={props.className} data-due-editor="">
      <DateField id={`due-${a.id}`} aria-label={t("open.chip.due_change", { text: plainTitle(a.text) })} autoFocus value={a.due ?? ""} readWords={readWords} onChange={(e) => pick(e.target.value)} />
    </div>
  );
}
