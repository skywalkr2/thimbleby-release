// "Needs a date" (design 7.5): the open to-dos with no date that the person owns or has told someone about, at the top of
// the to-dos, each with a date picker. Picking a day sets the to-do's date as the person's own change, at once, with Undo; it
// drops the words an old date was read from and leaves the group on its own. Nothing here guesses a date.
import { useState } from "react";
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { day, writtenDay } from "../lib/dates";
import type { ListChoice } from "../lib/list-choice";
import type { OpenAction } from "../lib/open-items";
import type { KeptRows } from "../lib/ticked-rows";
import { shortTitle } from "../lib/title-dates";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { DateField } from "../ui/DateField";
import { Icon } from "../ui/Icon";
import { GroupLabel } from "../ui/GroupLabel";
import { RowList } from "../ui/RowList";
import { ActionRow } from "./OpenItems";
import styles from "./OpenItems.module.css";
import { undoInOrder } from "../lib/undo-outcome";

/** A day typed or picked in full: four digits for the year, so a year half typed is never saved. */
const FULL_DAY = /^(19|2\d)\d\d-\d\d-\d\d$/;

/** How many rows the card shows before "Show N more". */
export const NEEDS_DATE_SHOWN = 5;

/** `onOpen` runs as the cursor reaches the field, so the panel beside the list shows the to-do being dated. */
/** A date field that saves the moment a whole day is picked or read from typed words ("Friday"): there is no button to press.
 * The field's name is `label`, never a visible label. */
function DayAndSet(props: { id: string; label: string; onSet: (day: string) => void; onOpen?: () => void }) {
  const { t } = useWords();
  // Words the box cannot read itself ("next Tuesday") are read by the same reader the add box uses.
  const readWords = (text: string) =>
    api
      .checkTodoDay({ words: text })
      .then((view) => (view.status === "ok" && view.day ? view.day : null))
      .catch(() => null);
  return (
    <div className={styles.pick} onFocus={props.onOpen}>
      <DateField
        id={props.id}
        aria-label={props.label}
        placeholder={t("open.needs_date.placeholder")}
        readWords={readWords}
        value=""
        onChange={(e) => {
          if (FULL_DAY.test(e.target.value)) props.onSet(e.target.value);
        }}
      />
    </div>
  );
}

/** `hint` names the wording of the note under the group (its `.one` and `.other` forms), for a screen where the dated to-do goes
 * somewhere other than the list below. `every`: every to-do that needs a date, where `rows` are those on the page of the list that is shown; the page then holds how many show,
 * and the button that gives them all a day says how many that is. */
export function NeedsADate(props: { rows: OpenAction[]; every?: readonly OpenAction[]; kept: KeptRows | null; first?: boolean; hint?: string; headless?: boolean; choice?: ListChoice }) {
  const { t, tn } = useWords();
  const act = useAct();
  const [expanded, setExpanded] = useState(false);
  const [bulk, setBulk] = useState(false);
  if (props.rows.length === 0) return null;
  // A to-do just ticked keeps its row and its Undo, and is not one that needs a date any more.
  const open = (props.every ?? props.rows).filter((a) => !props.kept?.has(a.id));
  const waiting = new Set((expanded || props.every ? [] : open.slice(NEEDS_DATE_SHOWN)).map((a) => a.id));
  const shown = props.rows.filter((a) => !waiting.has(a.id));
  // One day for all is for those with none: a day still to be checked is kept or changed in its own row.
  const undated = open.filter((a) => !a.due);
  const hidden = waiting.size;
  const edit = (row: OpenAction, picked: string) => api.editRecord({ kind: "action", id: row.id, fields: { due: picked, due_words: null, due_check: false }, read_version: row.version });
  const setDay = (row: OpenAction, picked: string) => {
    if (!FULL_DAY.test(writtenDay(picked))) return;
    void act(
      () => edit(row, picked),
      (result) => ({
        message: t("open.needs_date.saved", { text: shortTitle(row.text), date: day(picked) }),
        undo: () => api.undo(result.changeset),
      }),
      undefined,
      { once: `needs-date:${row.id}:${picked}`, key: "needs-date" },
    );
  };
  // One day for every to-do in the card, as one act with one Undo.
  const setEvery = (picked: string) => {
    if (!FULL_DAY.test(picked)) return;
    void act(
      async () => {
        const changesets: string[] = [];
        for (const row of undated) changesets.push((await edit(row, picked)).changeset);
        return changesets;
      },
      (changesets) => ({
        message: t("open.needs_date.saved_all", { n: String(changesets.length), date: day(picked) }),
        undo: () => undoInOrder(changesets.map((changeset) => () => api.undo(changeset))),
      }),
      undefined,
      { once: `needs-date:all:${picked}`, key: "needs-date" },
    );
    setBulk(false);
  };
  return (
    <section
      className={styles.needs}
      aria-labelledby={props.headless ? undefined : "needs-date-title"}
      aria-label={props.headless ? t("open.needs_date.title") : undefined}
      data-needs-date=""
    >
      {!props.headless && (
        <>
          <GroupLabel as="h2" id="needs-date-title" count={open.length} className={styles.needsHead}>
            {t("open.needs_date.title")}
          </GroupLabel>
          <p className="hint">{tn(props.hint ?? "open.needs_date.hint", open.length)}</p>
        </>
      )}
      {/* The same row as every other to-do (circle, title, meta, menu), with the date picker as its one primary. */}
      <RowList aria-label={t("open.needs_date.list")} data-needs-rows="">
        {shown.map((a) => (
          <ActionRow
            key={a.id}
            action={a}
            inlineOrigin
            kept={props.kept}
            data-needs-row=""
            choice={props.choice}
            primary={
              <>
                {a.due && (
                  <Button size="sm" aria-label={t("open.needs_date.keep_label", { date: day(a.due), text: shortTitle(a.text) })} onClick={() => setDay(a, a.due ?? "")}>
                    {t("open.needs_date.keep", { date: day(a.due) })}
                  </Button>
                )}
                <DayAndSet id={`needs-date-${a.id}`} label={t("open.needs_date.pick", { text: shortTitle(a.text) })} onSet={(d) => setDay(a, d)} onOpen={props.choice ? () => props.choice?.choose(a.id) : undefined} />
              </>
            }
          />
        ))}
      </RowList>
      {(hidden > 0 || undated.length > 1) && (
        <div className={styles.needsFoot}>
          {hidden > 0 && (
            <Button variant="quiet" size="sm" data-show-more="needs-date" onClick={() => setExpanded(true)}>
              {tn("open.show_more", hidden)}
            </Button>
          )}
          {undated.length > 1 &&
            (bulk ? (
              <DayAndSet id="needs-date-all" label={t("open.needs_date.all_label", { n: String(undated.length) })} onSet={setEvery} />
            ) : (
              <Button variant="quiet" size="sm" onClick={() => setBulk(true)}>
                {undated.length > shown.length ? t("open.needs_date.all_pages", { n: String(undated.length) }) : t("open.needs_date.all")}
              </Button>
            ))}
        </div>
      )}
    </section>
  );
}

/** Where "Needs a date" is only counted: a line that says how many to-dos have no date and links to the one place they are listed
 * in full, To-dos, where each has its date picker. Nothing at all with none. */
export function NeedsADateLink(props: { rows: OpenAction[]; note: string }) {
  const { t, tn } = useWords();
  if (props.rows.length === 0) return null;
  return (
    <p className="hint" data-needs-date-link="">
      {tn(props.note, props.rows.length)}{" "}
      <ButtonLink variant="quiet" size="sm" href={viewHref("work/open")}>
        {t("schedule.timeline.needs_open")}
      </ButtonLink>
    </p>
  );
}

/** The to-dos that need a date, listed at the foot of the list under one line that counts them ("2 to-dos need a date"), each with
 * its date picker beside it, never behind a button. Nothing at all with none. */
export function NeedsADateLine(props: { rows: OpenAction[]; every: readonly OpenAction[]; kept: KeptRows; choice?: ListChoice }) {
  const { tn } = useWords();
  if (props.rows.length === 0) return null;
  const open = props.every.filter((a) => !props.kept.has(a.id)).length;
  return (
    <li className={styles.needsLine} data-needs-date-line="">
      {open > 0 && (
        <div className={styles.needsLineRow}>
          <Icon name="calendar" size={16} />
          <span>{tn("open.needs_date.line", open)}</span>
        </div>
      )}
      <NeedsADate rows={props.rows} every={props.every} kept={props.kept} headless choice={props.choice} />
    </li>
  );
}
