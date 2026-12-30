// The week ahead (design 6.32): the assistant's reading of the coming week as one card, a sentence on the week and one row
// for each thing that happens in it, each with its day or window, its words and a link to its source. It stands in the Monday
// briefing as that card, and above the Schedule's Week as one line ("Wed off (Veterans Day) · 3 working days left · 6 things
// worth a look") that opens in place to the same sentence and rows. With no reading the rows are built by rules and there is no
// sentence. What is dated in the week beside the most rows the card holds is counted in one button that shows it. "Leave out" leaves a row out, with Undo; "Ask again" asks for a new reading. A week the card does not share with the
// days beside it (the weekend belongs to the next week) is named "Next week".
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { NO_RECORD_ACTS, useAct } from "../lib/act";
import { dayAndTime, shortDay, wallTime, weekday } from "../lib/dates";
import { useMoney } from "../lib/money";
import { plainDates } from "../lib/read";
import { shortTitle } from "../lib/title-dates";
import { onSide, useSideFilter } from "../lib/sides";
import { eventPageView, recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { BehindNote } from "./DraftNotes";
import styles from "./WeekAhead.module.css";
import { undone } from "../lib/undo-outcome";

type Row = S["WeekAheadRowView"];

/** Where a row's source opens: the page of the record it comes from. */
export function rowHref(row: Row): string {
  const { kind, id } = row.link;
  return viewHref(kind === "snapshot" ? eventPageView(id, row.from_day) : recordView(kind, id));
}

type T = ReturnType<typeof useWords>["t"];

/** The week's days off and the working days left, as one sentence; empty when no day is off. Shared by the card and Today's rail. */
export function daysOffSentence(data: S["WeekAheadView"], t: T): string {
  if (data.days_off.length === 0) return "";
  return t(data.working_days === 0 ? "week_ahead.days_off_none" : data.working_days === 1 ? "week_ahead.days_off_one" : "week_ahead.days_off", {
    days: data.days_off.map((d) => `${shortDay(d.day)} (${d.reason})`).join(", "),
    count: data.working_days,
  });
}

type Tn = ReturnType<typeof useWords>["tn"];

/** A row's day or days, with the time its record starts when it has one; `write` is how a day is written. */
export function rowWhen(row: Row, t: T, write: (iso: string) => string = shortDay): string {
  if (row.to_day && row.to_day !== row.from_day) return t("week_ahead.when.window", { start: write(row.from_day), end: write(row.to_day) });
  return row.at ? t("week_ahead.when.at", { day: write(row.from_day), time: wallTime(`T${row.at}`) }) : write(row.from_day);
}

/** Where the reading last asked for stands: with the assistant, waiting for the go, or stopped and why; none when there is nothing to say. */
function askedStatus(data: S["WeekAheadView"], t: T, money: (usd: number) => string): string | null {
  if (data.asked === "working") return t("week_ahead.reading");
  if (data.asked === "needs_go") return data.estimate_usd != null ? t("week_ahead.needs_go_cost", { cost: money(data.estimate_usd) }) : t("week_ahead.needs_go");
  if (data.asked !== "stopped") return null;
  return data.waiting ? t("week_ahead.stopped_why", { why: data.waiting }) : t("week_ahead.stopped");
}

/** Asks for a new reading of the week. */
export function useReadAgain(): () => void {
  const act = useAct();
  return () => void act(() => api.readWeekAhead(), undefined, undefined, NO_RECORD_ACTS.readWeek);
}

/** The week ahead as every screen draws it: the rows on the side picked, without those Today's agenda lists when `leaveOutAgenda`, and the
 * sentence on the week when it is about the rows shown. */
export function useWeek(leaveOutAgenda: boolean, enabled = true) {
  const { t, tn } = useWords();
  const money = useMoney();
  const filter = useSideFilter();
  const week = useQuery({ queryKey: ["week-ahead"], queryFn: api.weekAhead, enabled });
  const agenda = useQuery({ queryKey: ["today", "agenda"], queryFn: api.agenda, enabled: enabled && leaveOutAgenda });
  const data = week.data;
  const listed = new Set(leaveOutAgenda ? (agenda.data ?? []).map((a) => a.snapshot) : []);
  // Under a side's filter the rows are that side's and those on no side, and there is no sentence: it reads the whole week.
  const filtered = filter.choice !== "all";
  const beside = data?.more ?? [];
  const every = [...(data?.rows ?? []), ...beside];
  const here = (row: Row) => onSide(row.side, filter.choice) && !listed.has(row.link.id);
  const first = (data?.rows ?? []).filter(here);
  const more = beside.filter(here);
  const leftOut = first.length + more.length < every.filter((row) => onSide(row.side, filter.choice)).length;
  return {
    data,
    failed: week.isError,
    // With no agenda to read, nothing is left out; while it is being read, a row that will be left out would show for a moment.
    pending: week.isPending || (leaveOutAgenda && agenda.isPending),
    fetching: week.isFetching || agenda.isFetching,
    every,
    first,
    more,
    filtered,
    leftOut,
    byDay: () => [...first, ...more].sort((a, b) => a.from_day.localeCompare(b.from_day)),
    sentence: data?.sentence && !filtered && !leftOut ? plainDates(data.sentence) : "",
    status: data ? askedStatus(data, t, money) : null,
    daysOff: data ? daysOffSentence(data, t) : "",
    emptyWords: weekEmpty(data, { filtered, leftOut, some: every.length > 0 }, t, tn),
  };
}

/** What a week with no rows to show says: nothing while it is being read, or when its days off say it. */
function weekEmpty(data: S["WeekAheadView"] | undefined, is: { filtered: boolean; leftOut: boolean; some: boolean }, t: T, tn: Tn, entries?: number, next = false): string {
  if (!data) return "";
  if ((data.state === "empty" && (data.days_off.length === 0 || !!entries)) || ((is.filtered || is.leftOut) && is.some)) return entries ? tn("week_ahead.entries", entries) : t(next ? "week_ahead.empty_next" : "week_ahead.empty");
  return "";
}

/** `entries`: how many entries the days beside the card hold; a card with no rows of its own then says that many are listed below, never that nothing is dated (the card's own week only). `leaveOutAgenda`: on Today, a row whose record Today's agenda already lists is left out, so the card is never a copy of Today. `compact`: the Schedule's one line, which opens in place; it is drawn only when it has something to say. `shown`: the first and last of the days the screen draws beside the card; a card whose week starts after them is named "Next week", and gives no count of the days beside it. */
export function WeekAhead(props: { leaveOutAgenda?: boolean; entries?: number; compact?: boolean; shown?: { first: string; last: string } }) {
  const { t, tn } = useWords();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const act = useAct();
  const askAgain = useReadAgain();
  const week = useWeek(!!props.leaveOutAgenda);
  const { data, every, first, more, filtered, leftOut, status } = week;
  if (week.failed) return <p className="hint" data-week-ahead="failed">{t("week_ahead.load_failed")}</p>;
  if (!data || week.pending) return null;
  const worthALook = first.length + more.length;
  // With every row of the card's own left out or on another side, what is beside them is the list.
  const rows = all || first.length === 0 ? week.byDay() : first;
  // A row's words as Today shows a to-do's: a day written out as year-month-day reads as a day.
  const wordsOf = (row: Row) => shortTitle(row.words, row.from_day);
  // The card's week is the next one when it starts after the last day the screen draws: its words say so, and no count of the days beside it is made for it.
  const next = !!props.shown && data.first > props.shown.last;
  const entries = next ? undefined : props.entries;
  const empty = weekEmpty(data, { filtered, leftOut, some: every.length > 0 }, t, tn, entries, next);
  // When the assistant read the week, and that the days are the records' own now: the words are from then, the days are not.
  const readWhen = data.state === "read" && data.read_at ? (
    <p className={styles.sub} data-week-ahead-read-at="">{t("week_ahead.read_at", { when: dayAndTime(data.read_at) })}</p>
  ) : null;
  const readAgain = (
    <Button size="sm" variant="secondary" disabled={!data.read_again} onClick={askAgain} data-week-ahead-again="">
      {t("week_ahead.read_again")}
    </Button>
  );
  const leaveOut = (row: Row) => (
    <Button
      size="sm"
      variant="secondary"
      onClick={() =>
        void act(
          () => api.setAsideWeekAhead(row.link.id),
          (kept) => ({ message: t("week_ahead.left_out"), undo: () => undone(api.restoreWeekAhead(kept.previous)) }),
        )
      }
    >
      {t("week_ahead.not_this_week")}
    </Button>
  );
  const rowList = (
    <>
      <ul className={styles.rows}>
        {rows.map((row) => (
          <li key={row.link.id} className={styles.row} data-week-ahead-row={row.link.id}>
            <span className={styles.when}>{rowWhen(row, t)}</span>
            <span className={styles.words}>
              <a href={rowHref(row)} aria-label={t("week_ahead.open", { words: wordsOf(row) })}>{wordsOf(row)}</a>
              {row.kind !== "entry" && <span className={styles.kind}>{t(`week_ahead.kind.${row.kind}`)}</span>}
              {filtered && !row.side && <span className={styles.kind} data-every-side="">{t("queue.every_side")}</span>}
            </span>
            {leaveOut(row)}
          </li>
        ))}
      </ul>
      {first.length > 0 && more.length > 0 && (
        <div>
          <Button size="sm" variant="secondary" aria-expanded={all} onClick={() => setAll(!all)} data-week-ahead-more="">
            {all ? t("week_ahead.fewer") : tn("week_ahead.more", more.length)}
          </Button>
        </div>
      )}
    </>
  );
  if (props.compact) {
    // One line: what is off, how many working days there are, how many things are worth a look. Nothing to say, no line.
    const { sentence } = week;
    const off = data.days_off.length === 0 ? "" : data.days_off.length === 1 ? t("week_ahead.line.off_one", { day: weekday(data.days_off[0].day), reason: data.days_off[0].reason }) : t("week_ahead.line.off_many", { days: data.days_off.map((d) => `${weekday(d.day)} (${d.reason})`).join(", ") });
    const working = data.days_off.length === 0 ? "" : tn(next ? "week_ahead.line.working" : "week_ahead.line.working_left", data.working_days);
    const worth = rows.length > 0 ? tn("week_ahead.line.worth", worthALook) : "";
    const parts = [off, working, worth, status ?? ""].filter(Boolean);
    if (parts.length === 0 && !sentence) return null;
    const line = [next ? t("week_ahead.title.next") : "", parts.join(" · ")].filter(Boolean).join(": ");
    const body = sentence || rows.length > 0;
    return (
      <section className={styles.line} aria-label={next ? t("week_ahead.title.next") : t("week_ahead.title")} data-week-ahead={data.state} data-week-ahead-line="" data-week-ahead-week={next ? "next" : "this"}>
        <div className={styles.lineHead}>
          {body ? (
            <button type="button" className={styles.lineButton} aria-expanded={open} onClick={() => setOpen(!open)} data-week-ahead-toggle="">
              <span aria-hidden="true" className={styles.caret} data-open={open ? "" : undefined} />
              <span>{line || t("week_ahead.sub")}</span>
            </button>
          ) : (
            <p className={styles.lineText}>{line}</p>
          )}
        </div>
        {open && body && (
          <div className={styles.lineBody}>
            {sentence && (
              <>
                <p className={styles.sub}>{t("week_ahead.sub")}</p>
                <p className={styles.sentence} data-week-ahead-sentence="">{sentence}</p>
              </>
            )}
            {rows.length > 0 && rowList}
            {readWhen}
            <BehindNote coverage={data.coverage} />
            <div>{readAgain}</div>
          </div>
        )}
      </section>
    );
  }
  return (
    <section className={styles.card} aria-labelledby="week-ahead-title" data-week-ahead={data.state}>
      <div className={styles.head}>
        <h2 id="week-ahead-title" className={styles.title}>
          {next ? t("week_ahead.title.next") : t("week_ahead.title")}
        </h2>
        {readAgain}
      </div>
      {status && <p className="hint" data-week-ahead-status="">{status}</p>}
      {data.days_off.length > 0 && (
        <p className={styles.sentence} data-week-ahead-days-off="">
          {week.daysOff}
        </p>
      )}
      {week.sentence && <p className={styles.sub}>{t("week_ahead.sub")}</p>}
      {week.sentence && <p className={styles.sentence} data-week-ahead-sentence="">{week.sentence}</p>}
      {rows.length === 0 ? empty && <p className={styles.quiet}>{empty}</p> : rowList}
      {readWhen}
      <BehindNote coverage={data.coverage} />
    </section>
  );
}
