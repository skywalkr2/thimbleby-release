// Today's right column (design 7.7), in the order of use: the day's schedule, always first and always drawn; the week's goals and what came
// in, each one folded line when there is something in it; then an add-on's Today panels, folded alike. What needs the person and the
// brief are beside it in the wide column, so nothing here is work. With one column these come after them in this same order. The column
// stays in view while the page scrolls, as long as all of it fits in the window, and is never a scroll area of its own. A card below
// another waits, unseen, until the one above it has answered, so nothing is pushed down while the page loads.
import { useEffect, useRef } from "react";
import { stickyTop, useStickyWhenFits } from "../lib/sticky";
import { useSetupOpen } from "../lib/setup-open";
import { useWords } from "../lib/wording";
import { settingsView, viewHref, type View } from "../lib/views";
import { useCameInCard } from "./CameInCard";
import { PluginPanels } from "./PluginPanels";
import { RailFolds } from "./RailPanel";
import { useScheduleCard } from "./ScheduleCard";
import { useThisWeekCard } from "./ThisWeekCard";
import styles from "./Today.module.css";

/** `onAddSource` opens Sources with the add form open; it is offered only once setup is finished (while it is open, setup offers it).
 * `mondayShown` is whether the Monday briefing is on the page, which holds the week's goals in full. `aboveHeld` is whether what stands
 * above these cards in one column has not answered yet. */
export function TodayRail(props: { onView: (view: View) => void; onAddSource?: () => void; onOpenRecord?: (kind: string, id: string) => void; mondayShown?: boolean; aboveHeld?: boolean }) {
  const { t } = useWords();
  const setupOpen = useSetupOpen();
  const add = setupOpen ? undefined : (props.onAddSource ?? (() => props.onView(settingsView("connections"))));
  const open = props.onOpenRecord ?? (() => {});
  // The Schedule card is always drawn and, with no calendar connected, links to Connections while setup is open too.
  const schedule = useScheduleCard(add, viewHref(settingsView("connections")));
  const goals = useThisWeekCard(!!props.mondayShown);
  const cameIn = useCameInCard();
  const rail = useRef<HTMLDivElement>(null);
  const sticks = useStickyWhenFits(rail, stickyTop);
  // Drawn only once it is known to have something to say, so no card comes only to go; and while it asks again it stays as it was.
  const wasDrawn = useRef(false);
  const showCameIn = cameIn.settled ? cameIn.drawn : wasDrawn.current;
  useEffect(() => {
    wasDrawn.current = showCameIn;
  }, [showCameIn]);
  const goalsHeld = !schedule.settled;
  const cameInHeld = goalsHeld || !goals.settled;
  const settled = !props.aboveHeld && !cameInHeld && cameIn.settled;
  return (
    <RailFolds>
      <div
        ref={rail}
        className={`${styles.rail} ${styles.calm}`}
        role="group"
        aria-label={t("today.rail.label")}
        data-region=""
        data-today-rail=""
        data-settled={settled ? "" : undefined}
        data-sticky={sticks ? "" : undefined}
        data-held={props.aboveHeld ? "" : undefined}
      >
        {schedule.card}
        {goals.drawn && <div data-held={goalsHeld ? "" : undefined}>{goals.card}</div>}
        {showCameIn && <div data-held={cameInHeld ? "" : undefined}>{cameIn.card}</div>}
        <div data-held={settled ? undefined : ""}>
          <PluginPanels onOpenRecord={open} />
        </div>
      </div>
    </RailFolds>
  );
}
