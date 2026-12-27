// Today's cards beside and under the queue (design 7.7). With two columns or three the Schedule and Came in stand under the list in the wide middle,
// side by side (drawn into `daySlot`), and the right column holds the Briefing (the morning brief or the evening wrap-up) first,
// then This week and how far setup is. With one they are one column under the list in that same order, and on the phone each
// folds to one line. The Schedule card is always drawn; the others are drawn when they have something, and a right column with
// nothing in it gives its width to the middle. With two a line the person opens shows in the right column in place of its cards,
// so the list, the Schedule and Came in hold still. The right column stays in view while the page scrolls, as long as all of it
// fits in the window. A card below another waits, unseen, until the one above it has answered, so nothing on the page is pushed
// down while it loads. When nothing but the Schedule's own "nothing today" is there and the queue is empty, one line says so. What
// needs the person is the queue, and a to-do is acted on in To-dos and questions, so neither the priorities nor the to-dos are
// cards. An add-on's Today panels come last, each folded to one line.
import { useRef, useState, type Ref } from "react";
import { createPortal } from "react-dom";
import { stickyTop, useStickyWhenFits } from "../lib/sticky";
import { useSetupOpen } from "../lib/setup-open";
import { useWords } from "../lib/wording";
import { settingsView, viewHref, type View } from "../lib/views";
import { BriefCard, briefClosed, hasBrief, useBrief, useBriefClosings } from "./BriefCard";
import { useCameInCard } from "./CameInCard";
import { PluginPanels } from "./PluginPanels";
import { RailFolds } from "./RailPanel";
import { useScheduleCard } from "./ScheduleCard";
import { useThisWeekCard } from "./ThisWeekCard";
import styles from "./Today.module.css";

/** The rail's cards. `onAddSource` opens Sources with the add form open; it is offered only once setup is finished (while it is
 * open the setup line offers it). With a `workspace` the Briefing card is the form that is due. `queueEmpty` is whether the
 * queue has nothing for the person, which is when an empty rail says so. */
export function TodayRail(props: {
  onView: (view: View) => void;
  onAddSource?: () => void;
  workspace?: string;
  onOpenRecord?: (kind: string, id: string) => void;
  queueEmpty?: boolean;
  /** The element a line's items are drawn into, beside the list, and whether a line is open there (the cards then give way to it). */
  detailRef?: Ref<HTMLDivElement>;
  detailOpen?: boolean;
  /** The element the setup card is drawn into, after the other cards. */
  setupRef?: Ref<HTMLDivElement>;
  /** Where the Schedule and Came in are drawn beside a right column: under the list, in the middle (null until that place is on the page).
   * Not given, they are the first of the rail's own cards. */
  daySlot?: HTMLElement | null;
  /** Whether the list above the cards has not answered yet: the cards under it wait, unseen, so its rows never push them down. */
  queuePending?: boolean;
}) {
  const { t } = useWords();
  const setupOpen = useSetupOpen();
  const add = setupOpen ? undefined : (props.onAddSource ?? (() => props.onView(settingsView("connections"))));
  const open = props.onOpenRecord ?? (() => {});
  // The Briefing card closing for the day changes what is drawn, so the rail draws again.
  const [, closed] = useState(0);
  useBriefClosings();
  const brief = useBrief(null);
  const briefing = props.workspace ? { settled: !brief.isPending, drawn: hasBrief(brief.data, props.workspace) } : { settled: true, drawn: false };
  // The Schedule card is always drawn and, with no calendar connected, links to Connections while setup is open too.
  const schedule = useScheduleCard(add, viewHref(settingsView("connections")));
  const cameIn = useCameInCard(add);
  // This week is in the rail every day; the Monday form, on Today or asked for, holds the same in full and takes its place.
  const [askedMonday, setAskedMonday] = useState(false);
  const mondayShown = askedMonday || (!!props.workspace && hasBrief(brief.data, props.workspace) && brief.data?.form === "monday");
  const week = useThisWeekCard(mondayShown);
  const settled = briefing.settled && schedule.settled && cameIn.settled && week.settled;
  const nothing = settled && !briefing.drawn && !schedule.drawn && !cameIn.drawn && !week.drawn;
  const briefCard =
    (briefing.drawn || (props.workspace && briefClosed(brief.data, props.workspace))) && props.workspace ? (
      <BriefCard workspace={props.workspace} onOpenRecord={open} onOpenView={props.onView} onClosed={() => closed((n) => n + 1)} onAsked={(form) => setAskedMonday(form === "monday")} />
    ) : null;
  const rail = useRef<HTMLDivElement>(null);
  const sticks = useStickyWhenFits(rail, stickyTop);
  const inMiddle = props.daySlot !== undefined;
  const dayHeld = props.queuePending === true;
  const day = (
    <div className={`${styles.day} ${styles.calm}`} role="group" aria-label={t("today.day.label")} data-region={inMiddle ? "" : undefined} data-today-day="" data-held={dayHeld ? "" : undefined}>
      {schedule.card}
      {(cameIn.drawn || !cameIn.settled) && (
        <div data-held={!inMiddle && !schedule.settled ? "" : undefined}>{cameIn.card}</div>
      )}
      {nothing && props.queueEmpty && (
        <p className={styles.railNothing} data-rail-nothing="">
          {t("today.rail.nothing_else")}
        </p>
      )}
    </div>
  );
  // In one column these come after the day's cards, so they wait for those as well.
  const restHeld = !briefing.settled || !week.settled || (!inMiddle && (dayHeld || !schedule.settled || !cameIn.settled));
  return (
    <RailFolds>
      {props.daySlot && createPortal(day, props.daySlot)}
      <div
        ref={rail}
        className={`${styles.rail} ${styles.calm}`}
        role="group"
        aria-label={t(inMiddle ? "today.rail.label_beside" : "today.rail.label")}
        data-region=""
        data-today-rail=""
        data-settled={restHeld ? undefined : ""}
        data-sticky={sticks ? "" : undefined}
      >
        {props.detailRef && <div ref={props.detailRef} className={styles.railSlot} data-rail-detail="" />}
        {props.detailRef && props.detailOpen && (
          <p className={styles.railNothing} data-rail-returns="">
            {t("today.rail.returns")}
          </p>
        )}
        {!inMiddle && day}
        <div className={styles.railCards} hidden={props.detailOpen} data-held={restHeld ? "" : undefined}>
          {briefCard}
          {week.drawn && week.card}
          {props.setupRef && <div ref={props.setupRef} className={styles.railSlot} data-rail-setup="" />}
          <PluginPanels onOpenRecord={open} />
        </div>
      </div>
    </RailFolds>
  );
}
