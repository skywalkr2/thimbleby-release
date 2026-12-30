// The Today screen (design 7.7): what needs the person as a ranked list, with the brief under it while it is still to read, beside a short
// column that starts with the day's schedule. How many columns there are goes by the room Today itself has, never the window's
// (lib/widths.ts): two, or one with everything in that same order. A line opens under itself at every width; a review of many items
// opens in the panel at the window's edge.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { holdOthersForFirstScreen, stopHoldingOthers } from "../lib/read-order";
import { longDay, onTheClock } from "../lib/dates";
import { useIsNarrow, useMediaQuery, useWidth } from "../lib/media";
import { BOTH_MIN, PANE_QUERY } from "../lib/widths";
import { ShownLine, preferControl, useReveal } from "../lib/reveal";
import { onSide, useSideFilter } from "../lib/sides";
import { useQueue, useSideBare, useTodayCount } from "../lib/today";
import { settingsView, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { useSetupSteps } from "../lib/setup-next";
import { AreaFilter } from "./AreaFilter";
import { opensItems } from "./TodayDetail";
import { LearningNotice } from "./LearningNotice";
import { TodayQueue, type QueueHandlers, type Selection } from "./TodayQueue";
import { REVIEW_KINDS, ReviewSheet } from "./ReviewSheet";
import { TodayNext } from "./TodayNext";
import { TodayRail } from "./TodayRail";
import { BriefCard, BriefLink, briefClosed, hasBrief, useBrief, useBriefClosings } from "./BriefCard";
import { WhatWasDone } from "./WhatWasDone";
import styles from "./Today.module.css";

import { PageHeader } from "../ui/PageHeader";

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
}) {
  const { t, tn } = useWords();
  // The first screen's reads go before every other read of the page (read-order.ts); begun once per opening, while the screen draws.
  useState(holdOthersForFirstScreen);
  useEffect(() => {
    holdOthersForFirstScreen();
    return stopHoldingOthers;
  }, []);
  const area = useRef<HTMLDivElement>(null);
  const width = useWidth(area);
  const pageHoldsTwo = useMediaQuery(PANE_QUERY);
  const narrowLayout = useIsNarrow();
  const columns = !narrowLayout && (width === null ? pageHoldsTwo : width >= BOTH_MIN) ? 2 : 1;
  const [sheetSlot, setSheetSlot] = useState<HTMLElement | null>(null);
  const [newSlot, setNewSlot] = useState<HTMLElement | null>(null);
  const filter = useSideFilter();
  const queue = useQueue();
  const count = useTodayCount(filter.picked);
  const bare = useSideBare();
  // With setup unfinished, "nothing needs you" would be untrue: the heading says how many steps are left, which the list then holds.
  const steps = useSetupSteps();
  const [chosen, setSelected] = useState<Selection | null>(null);
  // A review that was open when its correction settled stays open on the line that replaces it, in the same place, with no moment
  // when its own line is gone (which would close the panel and send the cursor to the page).
  const replacedBy = chosen && queue.data && !queue.data.some((l) => l.key === chosen.key) ? queue.data.find((l) => l.replaces?.includes(chosen.key)) : undefined;
  const selected = useMemo<Selection | null>(() => (replacedBy ? { key: replacedBy.key, sendBack: false } : chosen), [replacedBy?.key, chosen]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (replacedBy) setSelected({ key: replacedBy.key, sendBack: false });
  }, [replacedBy?.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const reviewOpen = !!selected && !!queue.data?.some((l) => l.key === selected.key && REVIEW_KINDS.has(l.kind));
  // The brief that is due, until the person has read it. While that is still being asked a long list is drawn as it is beside a brief.
  useBriefClosings();
  const brief = useBrief(null);
  // Once the card is on the page it stays while Today is open, even when the last thing it told of is finished meanwhile: only the day,
  // the form, the side or "Done reading" takes it away.
  const briefKey = brief.data?.form ? `${brief.data.day}|${brief.data.form}|${filter.picked}` : null;
  const [briefKept, setBriefKept] = useState<string | null>(null);
  const briefHere = hasBrief(brief.data, props.workspace);
  if (briefHere && briefKept !== briefKey) setBriefKept(briefKey);
  const closedBrief = briefClosed(brief.data, props.workspace);
  const briefDrawn = briefHere || (briefKey !== null && briefKept === briefKey && !closedBrief);
  const briefDue = briefDrawn || brief.isPending;
  const [askedMonday, setAskedMonday] = useState(false);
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
    <div ref={area} className={styles.today} data-columns={columns}>
      <div className={styles.head}>
        <PageHeader
          title={greeting}
          subtitle={
            <>
              {longDay(new Date())}
              {/* With nothing in the list the card under the heading says so, and the line doesn't say it twice. */}
              {count === null || (count === 0 && filter.choice === "all" && !steps.length) ? null : count === 0 ? (
                <>
                  {" · "}
                  {filter.choice !== "all" ? t("sides.today.none", { side: filter.named }) : tn("today.needs.setup", steps.length)}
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
              {closedBrief && (
                <span className={styles.done}>
                  <span className={styles.doneDot}>{" ·\u00a0"}</span>
                  <BriefLink workspace={props.workspace} />
                </span>
              )}
              <TodayNext />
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
        handlers={handlers}
        workspace={props.workspace}
        sheetSlot={reviewOpen ? sheetSlot : undefined}
        briefDue={briefDue}
      />
      </ShownLine.Provider>
      {/* The brief waits, unseen, until the list above it has answered, so its rows never push it down. */}
      {briefDrawn && (
        <div className={styles.brief} data-today-brief="" data-held={queue.isPending ? "" : undefined}>
          <BriefCard workspace={props.workspace} onOpenRecord={props.onOpenRecord} onOpenView={props.onView} onAsked={(form) => setAskedMonday(form === "monday")} />
        </div>
      )}
      </div>
      {reviewOpen && selected && <ReviewSheet rowKey={selected.key} setSlot={setSheetSlot} onClose={() => setSelected(null)} />}
      <TodayRail
        onView={props.onView}
        onAddSource={props.onAddSource}
        onOpenRecord={props.onOpenRecord}
        mondayShown={askedMonday || (briefDrawn && brief.data?.form === "monday")}
        aboveHeld={columns === 1 && (queue.isPending || brief.isPending)}
      />
    </div>
  );
}
