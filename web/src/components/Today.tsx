// The Today screen (design 7.7): what needs the person as a ranked queue, the line that has the cursor in the inspector
// (from 1680px; from 1280px up to it a line's items open in the right column, below that under the line). From 1280px the schedule
// and what came in stand under the list, and the right column holds the briefing, the week and its goals, and how far setup is;
// under 1280px everything is one column in that order.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { holdOthersForFirstScreen, stopHoldingOthers } from "../lib/read-order";
import { longDay, onTheClock } from "../lib/dates";
import { useIsNarrow, useMediaQuery } from "../lib/media";
import { ShownLine, preferControl, useReveal } from "../lib/reveal";
import { onSide, useSideFilter } from "../lib/sides";
import { useQueue, useSideBare, useTodayCount } from "../lib/today";
import { settingsView, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { useReadiness } from "../lib/ai-ready";
import { useNoneText } from "./Coverage";
import { useNextSetupStep } from "../lib/setup-next";
import { AreaFilter } from "./AreaFilter";
import { opensItems } from "./TodayDetail";
import { LearningNotice } from "./LearningNotice";
import { TodayQueue, type QueueHandlers, type Selection } from "./TodayQueue";
import { REVIEW_KINDS, ReviewSheet, useFocusRailPanel, useReviewBack } from "./ReviewSheet";
import { TodayNext } from "./TodayNext";
import { TodayRail } from "./TodayRail";
import { ThisWeekLine } from "./ThisWeekCard";
import { WhatWasDone } from "./WhatWasDone";
import styles from "./Today.module.css";

import { PageHeader } from "../ui/PageHeader";
/** The width from which the inspector sits beside the queue (the layout's third column). */
const INSPECTOR_FROM = "(min-width: 1680px)";
/** The width from which the right column sits beside the queue; below the inspector's width a line's items open in it, so the queue
 * holds still. */
const RAIL_BESIDE = "(min-width: 1280px)";
/** The width under which the week has a line of its own under the date, being far down the page. */
const WEEK_LINE = "(max-width: 1099.98px)";

export function Today(props: {
  workspace: string;
  onView: (view: View) => void;
  onAddSource: () => void;
  onOpenGuide: (step?: string) => void;
  /** Opens the form that hands something to the assistant. */
  onHandIn?: () => void;
  onOpenAnswer?: (request: string) => void;
  /** Opens the form that adds an AI account, in Settings. */
  onAddAccount?: () => void;
  onOpenRecord: (kind: string, id: string) => void;
  /** The configured shortcut keys, for the inspector's "j / k". */
  shortcuts?: Record<string, string>;
}) {
  const { t, tn } = useWords();
  // The first screen's reads go before every other read of the page (read-order.ts); begun once per opening, while the screen draws.
  useState(holdOthersForFirstScreen);
  useEffect(() => {
    holdOthersForFirstScreen();
    return stopHoldingOthers;
  }, []);
  const beside = useMediaQuery(INSPECTOR_FROM);
  const wideWindow = useMediaQuery(RAIL_BESIDE);
  const weekLine = useMediaQuery(WEEK_LINE);
  const narrowLayout = useIsNarrow();
  const railBeside = wideWindow && !narrowLayout;
  const inRail = railBeside && !beside;
  // Where the right column takes a line's items and the setup card, and the middle the day's cards, once drawn (null until then).
  const [detailSlot, setDetailSlot] = useState<HTMLElement | null>(null);
  const [setupSlot, setSetupSlot] = useState<HTMLElement | null>(null);
  const [daySlot, setDaySlot] = useState<HTMLElement | null>(null);
  const [sheetSlot, setSheetSlot] = useState<HTMLElement | null>(null);
  const [newSlot, setNewSlot] = useState<HTMLElement | null>(null);
  const filter = useSideFilter();
  const queue = useQueue();
  const count = useTodayCount(filter.picked);
  const bare = useSideBare();
  const none = useNoneText();
  // With setup unfinished, "nothing needs you" would be untrue: setup is what is next, and the heading says which step.
  const setupNext = useNextSetupStep();
  // With no AI account, "nothing needs you" would be untrue whether or not setup's own step was left out.
  const readiness = useReadiness();
  const [chosen, setSelected] = useState<Selection | null>(null);
  // A review that was open when its correction settled stays open on the line that replaces it, in the same place, with no moment
  // when its own line is gone (which would close the panel and send the cursor to the page).
  const replacedBy = chosen && queue.data && !queue.data.some((l) => l.key === chosen.key) ? queue.data.find((l) => l.replaces?.includes(chosen.key)) : undefined;
  const selected = useMemo<Selection | null>(() => (replacedBy ? { key: replacedBy.key, sendBack: false } : chosen), [replacedBy?.key, chosen]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (replacedBy) setSelected({ key: replacedBy.key, sendBack: false });
  }, [replacedBy?.key]); // eslint-disable-line react-hooks/exhaustive-deps
  // An open review has room beside the queue only from 1280px (it takes the rail's place); below that, and on a phone, it is a sheet.
  const reviewOpen = !!selected && !!queue.data?.some((l) => l.key === selected.key && REVIEW_KINDS.has(l.kind));
  const sheet = reviewOpen && !inRail && !beside;
  useFocusRailPanel(detailSlot, reviewOpen && inRail ? selected!.key : null);
  // Back closes a review open in the rail, as it closes the sheet.
  useReviewBack(reviewOpen && inRail, () => {
    const key = selected?.key;
    setSelected(null);
    if (key) window.setTimeout(() => document.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(key)}"] [data-key="primary"], [data-line-key="${CSS.escape(key)}"]`)?.focus(), 0);
  });
  // A review shown in the inspector's column starts lower than the page's top (under the heading and filters): once it is open the
  // page moves just far enough that all of the pane, with its footer, is in the window.
  const reviewKey = reviewOpen && beside ? selected!.key : null;
  useEffect(() => {
    if (reviewKey) window.requestAnimationFrame(() => document.querySelector("[data-queue-inspector]")?.scrollIntoView?.({ block: "nearest" }));
  }, [reviewKey]);
  // The heading is a greeting for the time of day, with the person's first name once it is known.
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const first = (me.data?.full_name ?? "").trim().split(/\s+/)[0] ?? "";
  const hour = Math.floor(onTheClock(new Date()).minutes / 60);
  const part = hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening";
  const greeting = first ? t(`today.greeting.${part}`, { name: first }) : t(`today.greeting.${part}.plain`);

  // Another part of the screen asks for an answer or a question to be looked at: its line opens, with the cursor on it.
  const [shown, setShown] = useState<string | null>(null);
  // A line the side filter hides is still the one asked for: the person is offered the side that holds it (never All), and the
  // line opens once they take it.
  const open = (find: (l: NonNullable<typeof queue.data>[number]) => boolean) => {
    const found = queue.data?.find((l) => opensItems(l) && find(l));
    if (!found) return false;
    const hidden = hiddenBy(found.side);
    if (hidden) return hidden;
    setSelected({ key: found.key, sendBack: false });
    setShown(found.key);
    return true;
  };
  const hiddenBy = (side: Parameters<typeof onSide>[0]) =>
    side && !onSide(side, filter.choice) ? { hidden: side, name: filter.options.find((o) => o.id === side)?.name } : null;
  useReveal("changeset", (id) => open((l) => l.changeset === id));
  useReveal("question", (id) => open((l) => l.question === id));
  // A line named by its key (the briefing links to the queue line of what it lists): it opens, with the cursor on it.
  useReveal("line", (key) => {
    // A side's briefing names a clash by its own key, which the line for its run holds.
    const found = queue.data?.find((l) => l.key === key) ?? queue.data?.find((l) => l.holds?.includes(key));
    if (!found) return false;
    const hidden = hiddenBy(found.side);
    if (hidden) return hidden;
    setSelected({ key: found.key, sendBack: false });
    setShown(found.key);
    return true;
  });
  // The line is shown until the person does something else (a key or a click): its row takes the cursor whenever it is drawn.
  const taken = useRef<string | null>(null);
  const shownLine = useMemo(() => ({ key: shown, taken }), [shown]);
  useEffect(() => {
    if (!shown) return;
    const done = () => {
      taken.current = null;
      preferControl(null);
      setShown(null);
    };
    document.addEventListener("keydown", done, true);
    document.addEventListener("pointerdown", done, true);
    return () => {
      document.removeEventListener("keydown", done, true);
      document.removeEventListener("pointerdown", done, true);
    };
  }, [shown]);

  const handlers: QueueHandlers = {
    onOpenAiAccounts: () => props.onView(settingsView("ai")),
    onOpenHandover: () => props.onView("handover"),
    onOpenRules: () => props.onView("records/rules-review"),
    onOpenKnowledge: () => props.onView("records/knowledge"),
    onOpenAnswer: props.onOpenAnswer,
    onAddAccount: props.onAddAccount,
    onOpenSources: () => props.onView(settingsView("connections")),
    onOpenRecord: props.onOpenRecord,
    onOpenGuide: props.onOpenGuide,
    onHandIn: props.onHandIn,
    onOpenView: props.onView,
  };
  return (
    <div className={styles.today} data-review-open={reviewOpen && (inRail || beside) ? "" : undefined}>
      <div className={styles.head}>
        <PageHeader
          title={greeting}
          subtitle={
            <>
              {longDay(new Date())}
              {count === null ? null : count === 0 ? (
                <>
                  {" · "}
                  {filter.choice !== "all" ? t("sides.today.none", { side: filter.named }) : setupNext ? t("today.needs.setup_next", { step: setupNext.label }) : readiness === "none" ? t("today.needs.connect") : none}
                </>
              ) : (
                <>
                  {" · "}
                  {/* With a side picked the count says it is that side's, and a side with nothing of its own says so: the badge in the menu counts every side. */}
                  {filter.choice === "all" ? <strong>{tn("today.needs.count", count)}</strong> : bare ? t("sides.today.none", { side: filter.named }) : <strong>{tn("today.needs.count_side", count, { side: filter.named })}</strong>}
                </>
              )}
              {/* The room held for "N new" shows nothing until something is new, so it comes last in the line and never leaves a gap inside
                  it. On a phone what was done is a line of its own, and the room stays on the count's. */}
              {!narrowLayout && <WhatWasDone />}
              <span ref={setNewSlot} data-new-slot="" />
              {narrowLayout && <WhatWasDone />}
              <TodayNext />
              {weekLine && <ThisWeekLine />}
            </>
          }
          filters={<AreaFilter />}
        />
      </div>
      <div className={styles.center} data-today-center="">
      <LearningNotice />
      <ShownLine.Provider value={shownLine}>
      <TodayQueue
        newSlot={newSlot}
        selected={selected}
        onSelect={setSelected}
        beside={beside}
        handlers={handlers}
        shortcuts={props.shortcuts}
        workspace={props.workspace}
        detailSlot={inRail ? detailSlot : sheet ? sheetSlot : undefined}
        setupSlot={setupSlot}
      />
      </ShownLine.Provider>
      {railBeside && <div ref={setDaySlot} className={styles.daySlot} />}
      </div>
      {sheet && selected && <ReviewSheet rowKey={selected.key} setSlot={setSheetSlot} onClose={() => setSelected(null)} />}
      <TodayRail
        onView={props.onView}
        onAddSource={props.onAddSource}
        workspace={props.workspace}
        onOpenRecord={props.onOpenRecord}
        queueEmpty={count === 0}
        detailRef={inRail ? setDetailSlot : undefined}
        detailOpen={inRail && selected !== null}
        setupRef={setSetupSlot}
        daySlot={railBeside ? daySlot : undefined}
        queuePending={queue.isPending}
      />
    </div>
  );
}
