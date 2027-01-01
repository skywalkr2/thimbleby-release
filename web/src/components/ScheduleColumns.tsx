// The Week's columns when nothing in it has a time (design 7.7): a column for each day under the same headings as the time grid, each with
// its day off and everything that stands on the day, and no empty hours under them. Pressing an empty place on a day starts an entry there.
import { foldIdentical } from "../lib/calendar";
import { entryFoldKey } from "../lib/entry-fold";
import { useWords } from "../lib/wording";
import { AllDayStrip } from "./ScheduleAllDay";
import type { Calendars, Entry } from "./ScheduleEntry";
import { offWords, useDayHeads, type DayEntries } from "./ScheduleGrid";
import type { GroupRef } from "./ScheduleGroupCard";
import styles from "./Schedule.module.css";

export function DayColumns(props: {
  days: DayEntries[];
  today: string;
  /** The days nobody works by day, with the reason. */
  off: ReadonlyMap<string, string>;
  calendars: Calendars;
  selected: string | null;
  onOpen: (entry: Entry, date: string | null) => void;
  onOpenGroup: (group: GroupRef) => void;
  /** An empty place on a day was pressed. */
  onAdd?: (day: string) => void;
}) {
  const { t } = useWords();
  const { few, label } = useDayHeads(props.days, props.today);
  return (
    <div className={styles.scroller} role="region" aria-label={t("schedule.columns.region")}>
      <div className={styles.grid} style={{ ["--cols" as string]: props.days.length }} data-columns="" data-few={few ? "" : undefined}>
        <div aria-hidden="true" className={styles.corner} />
        {props.days.map((d) => (
          <h3 key={d.date} className={styles.colHead} data-day={d.date} data-today={d.date === props.today ? "" : undefined}>
            {label(d.date)}
          </h3>
        ))}
        <div className={styles.stripLabel}>{t("schedule.all_day")}</div>
        {props.days.map((d) => (
          <AllDayStrip
            key={d.date}
            date={d.date}
            label={`${t("schedule.all_day")}, ${label(d.date)}`}
            today={d.date === props.today}
            tight={props.days.length > 1}
            items={foldIdentical(d.all_day, entryFoldKey)}
            off={props.off.has(d.date) ? offWords(props.off.get(d.date) ?? "", t) : undefined}
            calendars={props.calendars}
            selected={props.selected}
            onOpen={props.onOpen}
            onMore={props.onOpenGroup}
            onAdd={props.onAdd && (() => props.onAdd?.(d.date))}
          />
        ))}
      </div>
    </div>
  );
}
