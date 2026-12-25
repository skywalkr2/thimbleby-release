// The one "Showing" control of the Schedule (design 7.7): the calendars, each with a tick box, in one menu. The button names what is
// shown ("All", or how many calendars). The side is the header's "Filter by side", as on every screen; the dots on the calendar are
// the sides' colors, named in that control's list. On a phone the calendars are the Filter sheet's.
import { DialogTrigger } from "react-aria-components";
import { useWords } from "../lib/wording";
import { FilterPill } from "../ui/FilterPill";
import { Popover } from "../ui/Popover";
import { Toggle } from "./ScheduleLegend";
import type { Calendars } from "./ScheduleEntry";
import styles from "./Schedule.module.css";

export function ScheduleShowing(props: { calendars: Calendars; hidden: Set<string>; onToggle: (id: string) => void }) {
  const { t } = useWords();
  const list = props.calendars.list ?? [];
  if (list.length < 2) return null;
  const hiddenCount = list.filter((c) => props.hidden.has(c.id)).length;
  const value = hiddenCount > 0 ? t("schedule.showing.some", { shown: list.length - hiddenCount, n: list.length }) : t("sides.filter.all");
  return (
    <div className={styles.showing} data-showing="">
      <DialogTrigger>
        <FilterPill label={t("schedule.showing.name")} value={value} aria-label={t("schedule.showing.open", { value })} title={value} data-showing-open="" />
        <Popover label={t("schedule.showing.label")} size="sm" placement="bottom end">
          <div className={styles.showingBody}>
            <section aria-labelledby="schedule-showing-calendars">
              <p className={styles.sheetCaption} id="schedule-showing-calendars">
                {t("schedule.legend.label")}
              </p>
              <ul className={styles.legendRows} aria-labelledby="schedule-showing-calendars" data-schedule-legend="">
                {list.map((calendar) => (
                  <li key={calendar.id}>
                    <Toggle calendar={calendar} off={props.hidden.has(calendar.id)} onToggle={props.onToggle} />
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </Popover>
      </DialogTrigger>
    </div>
  );
}
