// The one "Showing" control of the Schedule (design 7.7): the calendars and the kinds of thing that are in none (saved days, target days,
// finished to-dos, other people's), each with a tick box, in one menu. The button names what is shown ("All", or how many of them). The
// side is the header's "Filter by side", as on every screen; the dots on the calendar are the sides' colors, named in that control's
// list. On a phone the same lists are the Filter sheet's.
import { DialogTrigger } from "react-aria-components";
import { useWords } from "../lib/wording";
import { FilterPill } from "../ui/FilterPill";
import { Popover } from "../ui/Popover";
import { choicesOf, ScheduleLegend, type Choice } from "./ScheduleLegend";
import type { Calendars } from "./ScheduleEntry";
import styles from "./Schedule.module.css";

export function ScheduleShowing(props: { calendars: Calendars; kinds: readonly Choice[]; hidden: Set<string>; onToggle: (id: string) => void }) {
  const { t } = useWords();
  const all = choicesOf(props.calendars, props.kinds).all;
  if (all.length === 0) return null;
  const hiddenCount = all.filter((c) => props.hidden.has(c.id)).length;
  const value = hiddenCount > 0 ? t("schedule.showing.some", { shown: all.length - hiddenCount, n: all.length }) : t("sides.filter.all");
  return (
    <div className={styles.showing} data-showing="">
      <DialogTrigger>
        <FilterPill label={t("schedule.showing.name")} value={value} aria-label={t("schedule.showing.open", { value })} title={value} data-showing-open="" />
        <Popover label={t("schedule.showing.label")} size="sm" placement="bottom end">
          <ScheduleLegend calendars={props.calendars} kinds={props.kinds} hidden={props.hidden} onToggle={props.onToggle} />
        </Popover>
      </DialogTrigger>
    </div>
  );
}
