// The Month view (design 7.7): six weeks of days, each listing its first entries by time and saying how many more there are;
// the day opens Day view and "N more entries" opens the rest in place. The weeks share the window's height, so the whole month is in view
// without scrolling (never under a least row height, when the page scrolls instead); a day with more entries than its row holds lists them
// one line each, as many as fit, and counts the rest. In a narrow space a day keeps only its count and a row of dots, so nothing
// is wider than the window. Today is named in words for a screen reader, never only by color.
import { useLayoutEffect, useRef, useState } from "react";
import { dayOfMonth, day, weekday } from "../lib/dates";
import { Icon } from "../ui/Icon";
import { clashesOf, foldIdentical } from "../lib/calendar";
import { entryFoldKey } from "../lib/entry-fold";
import { useWords } from "../lib/wording";
import { offWords, type DayEntries } from "./ScheduleGrid";
import { groupKey, type GroupRef } from "./ScheduleGroupCard";
import { calendarsOf, EntryButton, entryKey, heldWords, ofNoCalendar, type Calendars, type Entry } from "./ScheduleEntry";
import styles from "./Schedule.module.css";

/** What makes two days' all-day entries the same one. */
const runId = (e: Entry) => `${e.kind}|${e.snapshot}|${e.title}`;

/** The most dots a day shows in a narrow space. */
const DOTS = 4;
/** The least height of a week's row, in px; with less room in the window the month scrolls instead. */
const ROW_MIN = 104;
/** The room, in px, kept under the month for the page's own margin. */
const BELOW_MONTH = 24;

/** How a day fits its row, once measured: `full` when its entries need more than the row holds in their usual two lines, so each is one
 * line; `cut`, how many it lists (the rest are counted in "N more entries"). */
type Fit = { full: boolean; cut?: number };

export function MonthGrid(props: {
  days: DayEntries[];
  today: string;
  /** The month being looked at (a day in it): days outside it are dimmed. */
  month: string;
  limit: number;
  calendars: Calendars;
  selected: string | null;
  onOpen: (entry: Entry, date: string | null) => void;
  onOpenDay: (date: string) => void;
  /** On a phone a day's button chooses it and its entries are listed under the month, instead of opening Day view. */
  listBelow?: boolean;
  /** The days nobody works, each with its reason (empty when none is given): hatched, and named in words, so it is never colour alone. */
  off?: ReadonlyMap<string, string>;
  /** A day's first clash, as the pane opens it; the day's clash mark is a button into it. */
  clashOf?: (date: string) => GroupRef | null;
  onOpenClash?: (clash: GroupRef) => void;
}) {
  const { t, tn } = useWords();
  const [chosen, setChosen] = useState<string | null>(null);
  // The height of a week's row: what the window leaves under the weekdays, shared by the weeks. None until measured (a test's page, which
  // measures nothing, keeps the setting's count of entries a day).
  const cellsRef = useRef<HTMLDivElement>(null);
  const [rowPx, setRowPx] = useState<number | null>(null);
  const [width, setWidth] = useState(0);
  // The least height a week needs for a full day's fewest entries (the setting's count) and its "N more": where the window's share is
  // less, the weeks grow together to it (and say so with `data-grown`), and the page scrolls.
  const [least, setLeast] = useState(0);
  useLayoutEffect(() => {
    const box = cellsRef.current;
    if (!box) return;
    const measure = () => {
      const top = box.getBoundingClientRect().top + window.scrollY;
      const weeks = Math.max(1, Math.ceil(props.days.length / 7));
      const px = top > 0 && !props.listBelow ? Math.max(ROW_MIN, least, Math.floor((window.innerHeight - top - BELOW_MONTH) / weeks)) : null;
      setRowPx((was) => (was === px ? was : px));
      setWidth((was) => (was === box.clientWidth ? was : box.clientWidth));
    };
    measure();
    window.addEventListener("resize", measure);
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(document.body);
    return () => {
      window.removeEventListener("resize", measure);
      watch?.disconnect();
    };
  }, [props.days.length, props.listBelow, least]);
  // How each day fits its row, measured after it is drawn: first every entry in two lines; a day they overflow then lists them one line
  // each, and then as many as fit above its "N more entries". Forgotten when the row, the width or the days change.
  const [fits, setFits] = useState<Record<string, Fit>>({});
  const drawing = `${rowPx}|${width}|${props.days.map((d) => `${d.date}.${d.all_day.length}.${d.timed.length}`).join()}`;
  const [fitFor, setFitFor] = useState(drawing);
  if (fitFor !== drawing) {
    setFitFor(drawing);
    setFits({});
  }
  // The days whose "N more entries" the person opened: the day lists every entry in its own cell, so nothing is a click away.
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  const toggleOpened = (date: string) =>
    setOpened((was) => {
      const next = new Set(was);
      if (next.has(date)) next.delete(date);
      else next.add(date);
      return next;
    });
  const chosenDay = props.listBelow ? props.days.find((d) => d.date === (chosen ?? props.today)) : undefined;
  const inMonth = (date: string) => date.slice(0, 7) === props.month.slice(0, 7);
  // An all-day entry that runs over several days is one bar across them: a day's entry joins the day before it and the day after it
  // in the same week row, when they hold the same entry.
  const allDayIds = props.days.map((d) => new Set(d.all_day.map(runId)));
  useLayoutEffect(() => {
    const box = cellsRef.current;
    if (!box || rowPx === null) return;
    const next: Record<string, Fit> = {};
    let need = 0;
    for (const cell of box.querySelectorAll<HTMLElement>("section[data-day]")) {
      const date = cell.dataset.day ?? "";
      const was = fits[date];
      const list = cell.querySelector<HTMLElement>("ul");
      const total = Number(cell.dataset.total ?? 0);
      if (!list || total === 0 || cell.hasAttribute("data-opened")) continue;
      const bottom = parseFloat(getComputedStyle(cell).paddingBottom || "0");
      if (was && was.cut !== undefined) {
        // Drawn with its cut: a day still past its row (its "N more" took two lines) lists one fewer, down to the setting's count, and past
        // that the weeks grow together to it.
        const over = list.getBoundingClientRect().bottom - (cell.getBoundingClientRect().top + rowPx - bottom);
        if (was.cut >= total || over <= 0.5) continue;
        if (was.cut > Math.min(total, props.limit)) next[date] = { full: true, cut: was.cut - 1 };
        else need = Math.max(need, Math.ceil(rowPx + over));
        continue;
      }
      const room = cell.getBoundingClientRect().top + rowPx - bottom - list.getBoundingClientRect().top;
      if (!was) {
        // Every entry drawn in its two lines: a day they fit is done; one they overflow is drawn again one line each.
        next[date] = list.scrollHeight <= room + 0.5 ? { full: false, cut: total } : { full: true };
        continue;
      }
      // One line each: as many as fit above the "N more entries" button, by where each row ends, never fewer than the setting's count.
      const rows = Array.from(list.children) as HTMLElement[];
      const gap = parseFloat(getComputedStyle(list).rowGap || "0") || 0;
      if (rows.length === 0 || rows[0].getBoundingClientRect().height <= 0) continue;
      if (list.scrollHeight <= room + 0.5) {
        next[date] = { full: true, cut: total };
        continue;
      }
      const top = cell.getBoundingClientRect().top;
      const more = (cell.querySelector<HTMLElement>("[data-month-more]")?.getBoundingClientRect().height ?? rows[0].getBoundingClientRect().height) + gap;
      const floor = Math.min(total, props.limit, rows.length);
      need = Math.max(need, Math.ceil(rows[floor - 1].getBoundingClientRect().bottom - top + more + bottom));
      const limit = top + rowPx - bottom - more;
      let fitting = 0;
      while (fitting < rows.length && rows[fitting].getBoundingClientRect().bottom <= limit + 0.5) fitting += 1;
      fitting = Math.min(total, Math.max(floor, fitting));
      // A day never says "1 more" (it would show that entry instead), so where all but one fit, one fewer is listed and the rest counted.
      next[date] = { full: true, cut: fitting === total - 1 ? Math.max(1, total - 2) : fitting };
    }
    if (need > rowPx + 1) setLeast((was) => Math.max(was, need));
    if (Object.keys(next).length > 0) setFits((was) => ({ ...was, ...next }));
  }, [fits, rowPx, drawing, props.limit]);
  const joins = (e: Entry, at: number) => ({ from: e.slot === "all_day" && at % 7 > 0 && allDayIds[at - 1]?.has(runId(e)), to: e.slot === "all_day" && at % 7 < 6 && allDayIds[at + 1]?.has(runId(e)) });
  return (
    <>
    <div className={styles.month} data-month="">
      <div className={styles.weekdays} aria-hidden="true">
        {props.days.slice(0, 7).map((d) => (
          <span key={d.date}>
            <span className={styles.weekdayName}>{weekday(d.date)}</span>
          </span>
        ))}
      </div>
      <div ref={cellsRef} className={styles.cells} style={rowPx !== null ? { ["--row" as string]: `${rowPx}px` } : undefined} data-grown={rowPx !== null && least > 0 && rowPx === least ? "" : undefined}>
        {props.days.map((d, at) => {
          // Identical all-day entries of a day (one sent message held by several mailboxes makes several due dates that are the same
          // to-do) are one with a count, as the week's strip folds them: the same rule, written once (`foldIdentical`).
          const strip = foldIdentical(d.all_day, entryFoldKey);
          const counted = new Map(strip.map((f) => [f.item, f.count]));
          const heldIn = new Map(strip.map((f) => [f.item, calendarsOf(f.items)]));
          const all = [...strip.map((f) => f.item), ...d.timed];
          // One hidden entry is shown instead of a pill as tall as the entry it hides; a day the person opened shows them all. Where the row
          // is measured, a day lists as many as its row holds (all of them while it is being measured).
          const expanded = opened.has(d.date);
          const fit = rowPx === null ? undefined : fits[d.date];
          const measured = rowPx === null ? (all.length - props.limit <= 1 ? all.length : props.limit) : (fit?.cut ?? all.length);
          const cut = expanded || all.length - measured <= 1 ? all.length : measured;
          const listed = all.slice(0, cut);
          const more = all.length - listed.length;
          const offReason = props.off?.get(d.date);
          const isOff = offReason !== undefined;
          const label = d.date === props.today ? t("schedule.day_today", { date: day(d.date) }) : day(d.date);
          return (
            <section
              key={d.date}
              className={styles.cell}
              aria-label={label}
              data-day={d.date}
              data-total={all.length}
              data-full={fit?.full && !expanded ? "" : undefined}
              data-opened={expanded ? "" : undefined}
              data-today={d.date === props.today ? "" : undefined}
              data-outside={inMonth(d.date) ? undefined : ""}
              data-off={isOff ? "" : undefined}
            >
              <div className={styles.dayRow}>
              <button type="button" className={styles.dayButton} onClick={() => (props.listBelow ? setChosen(d.date) : props.onOpenDay(d.date))} aria-pressed={props.listBelow ? chosenDay?.date === d.date : undefined}>
                <span className={styles.dayNumber} aria-hidden="true">
                  {dayOfMonth(d.date)}
                </span>
                {all.length > 0 && (
                  <span className={styles.count} aria-hidden="true">
                    {all.length}
                  </span>
                )}
                <span className="sr">
                  {(() => {
                    const held = heldWords([d], tn);
                    if (held.length === 0 && all.length > 0) held.push(tn("schedule.meetings", all.length));
                    return held.length > 0 ? t("schedule.month.day.held", { date: label, what: held.join(", ") }) : t("schedule.month.day.none", { date: label });
                  })()}
                  {isOff ? `. ${offWords(offReason, t)}` : ""}
                </span>
                {all.length > 0 && (
                  <span className={styles.dots} aria-hidden="true">
                    {all.slice(0, DOTS).map((e, i) => (
                      <span key={i} className={styles.dot} data-color={e.own || ofNoCalendar(e) ? undefined : props.calendars.color(e.source)} data-own={e.own || ofNoCalendar(e) ? "" : undefined} />
                    ))}
                  </span>
                )}
              </button>
              {(() => {
                  const ref = d.clashes.length > 0 ? (props.clashOf?.(d.date) ?? null) : null;
                  const body = (
                    <>
                      <Icon name="alert" size={14} />
                      <span className={styles.clashMarkText} aria-hidden="true">{tn("schedule.month.clash_count", clashesOf(d.clashes).length)}</span>
                      <span className={styles.clashMarkNum} aria-hidden="true">{clashesOf(d.clashes).length}</span>
                      <span className="sr">{tn("schedule.month.clash_sr", clashesOf(d.clashes).length)}</span>
                    </>
                  );
                  if (d.clashes.length === 0) return null;
                  // The mark opens the clash panel; where the day's clash can't be drawn as one it stays a plain mark.
                  return ref && props.onOpenClash ? (
                    <button type="button" className={`${styles.clashMark} ${styles.clashMarkButton}`} data-clash-mark="" data-clash-open={groupKey(ref.date, ref.start)} title={t("schedule.month.clash")} onClick={() => props.onOpenClash?.(ref)}>
                      {body}
                    </button>
                  ) : (
                    <span className={styles.clashMark} data-clash-mark="" title={t("schedule.month.clash")}>
                      {body}
                    </span>
                  );
                })()}
              </div>
              {isOff && (
                <p className={styles.offLabel} data-day-off="" title={offWords(offReason, t)}>
                  {t("schedule.day_off_plain")}
                  {offReason && <span className={styles.offReason}> · {offReason}</span>}
                </p>
              )}
              <ul className={styles.titles}>
                {listed.map((e, i) => (
                  <li key={`${entryKey(e, d.date)}:${i}`}>
                    <EntryButton entry={e} date={d.date} calendars={props.calendars} time bare tight count={counted.get(e)} heldIn={heldIn.get(e)} join={joins(e, at)} selected={props.selected === entryKey(e, d.date)} onOpen={props.onOpen} t={t} />
                  </li>
                ))}
                {(more > 0 || (expanded && all.length > (rowPx === null ? props.limit : (fit?.cut ?? props.limit)))) && (
                  <li>
                    <button type="button" className={styles.more} aria-expanded={expanded} onClick={() => toggleOpened(d.date)} data-month-more="">
                      {expanded ? t("schedule.month.fewer") : tn("schedule.more_entries", more)}
                    </button>
                  </li>
                )}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
    {chosenDay && (
      <section className={styles.dayList} aria-label={t("schedule.month.list", { date: day(chosenDay.date) })} data-month-day-list="">
        <h3 className={styles.caption}>{t("schedule.month.list", { date: day(chosenDay.date) })}</h3>
        {[...chosenDay.all_day, ...chosenDay.timed].length === 0 ? (
          <p className="hint">{t("schedule.month.list_empty")}</p>
        ) : (
          <ul className={styles.waitList}>
            {[...chosenDay.all_day, ...chosenDay.timed].map((e, i) => (
              <li key={`${entryKey(e, chosenDay.date)}:${i}`}>
                <EntryButton entry={e} date={chosenDay.date} calendars={props.calendars} time bare selected={props.selected === entryKey(e, chosenDay.date)} onOpen={props.onOpen} t={t} />
              </li>
            ))}
          </ul>
        )}
        <button type="button" className="link-button" onClick={() => props.onOpenDay(chosenDay.date)}>
          {t("schedule.month.open_day")}
        </button>
      </section>
    )}
    </>
  );
}
