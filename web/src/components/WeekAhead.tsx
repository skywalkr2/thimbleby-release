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

/** `entries`: how many entries the days beside the card hold; a card with no rows of its own then says that many are listed below, never that nothing is dated (the card's own week only). `leaveOutAgenda`: on Today, a row whose record Today's agenda already lists is left out, so the card is never a copy of Today. `compact`: the Schedule's one line, which opens in place; it is drawn only when it has something to say. `shown`: the first and last of the days the screen draws beside the card; a card whose week starts after them is named "Next week", and gives no count of the days beside it. */
export function WeekAhead(props: { headingLevel?: 2 | 3; leaveOutAgenda?: boolean; entries?: number; compact?: boolean; shown?: { first: string; last: string } }) {
  const { t, tn } = useWords();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const act = useAct();
  const money = useMoney();
  const filter = useSideFilter();
  const week = useQuery({ queryKey: ["week-ahead"], queryFn: api.weekAhead });
  const agenda = useQuery({ queryKey: ["today", "agenda"], queryFn: api.agenda, enabled: !!props.leaveOutAgenda });
  const data = week.data;
  const Head = props.headingLevel === 3 ? "h3" : "h2";
  if (week.isError) return <p className="hint" data-week-ahead="failed">{t("week_ahead.load_failed")}</p>;
  if (!data) return null;
  // Wait for the agenda before drawing, so a row that is left out never shows for a moment; with no agenda to read, the card is whole.
  if (props.leaveOutAgenda && agenda.isPending) return null;
  const listed = new Set(props.leaveOutAgenda ? (agenda.data ?? []).map((a) => a.snapshot) : []);
  // Under a side's filter the card shows that side's rows and those on no side (saying so), and no sentence: it reads the whole week.
  const filtered = filter.choice !== "all";
  const beside = data.more ?? [];
  const every = [...data.rows, ...beside];
  const onToday = every.filter((row) => onSide(row.side, filter.choice));
  const here = (row: Row) => onSide(row.side, filter.choice) && !listed.has(row.link.id);
  const first = data.rows.filter(here);
  const more = beside.filter(here);
  const worthALook = first.length + more.length;
  // With every row of the card's own left out or on another side, what is beside them is the list.
  const rows = all || first.length === 0 ? [...first, ...more].sort((a, b) => a.from_day.localeCompare(b.from_day)) : first;
  const leftOut = worthALook < onToday.length;
  const when = (row: Row) => {
    if (row.to_day && row.to_day !== row.from_day) return t("week_ahead.when.window", { start: shortDay(row.from_day), end: shortDay(row.to_day) });
    return row.at ? t("week_ahead.when.at", { day: shortDay(row.from_day), time: wallTime(`T${row.at}`) }) : shortDay(row.from_day);
  };
  // A row's words as Today shows a to-do's: a day written out as year-month-day reads as a day.
  const wordsOf = (row: Row) => shortTitle(row.words, row.from_day);
  const daysOffWords = daysOffSentence(data, t);
  // The card's week is the next one when it starts after the last day the screen draws: its words say so, and no count of the days beside it is made for it.
  const next = !!props.shown && data.first > props.shown.last;
  const entries = next ? undefined : props.entries;
  // Where the reading last asked for stands, said above the reading there already is: with the assistant, waiting for the go, or stopped and why.
  const status =
    data.asked === "working"
      ? t("week_ahead.reading")
      : data.asked === "needs_go"
        ? data.estimate_usd != null
          ? t("week_ahead.needs_go_cost", { cost: money(data.estimate_usd) })
          : t("week_ahead.needs_go")
        : data.asked === "stopped"
          ? data.waiting
            ? t("week_ahead.stopped_why", { why: data.waiting })
            : t("week_ahead.stopped")
          : null;
  // When the assistant read the week, and that the days are the records' own now: the words are from then, the days are not.
  const readWhen = data.state === "read" && data.read_at ? (
    <p className={styles.sub} data-week-ahead-read-at="">{t("week_ahead.read_at", { when: dayAndTime(data.read_at) })}</p>
  ) : null;
  const readAgain = (
    <Button size="sm" variant="secondary" disabled={!data.read_again} onClick={() => void act(() => api.readWeekAhead(), undefined, undefined, NO_RECORD_ACTS.readWeek)} data-week-ahead-again="">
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
            <span className={styles.when}>{when(row)}</span>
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
    const sentence = data.sentence && !filtered && !leftOut ? plainDates(data.sentence) : "";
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
        <Head id="week-ahead-title" className={styles.title}>
          {next ? t("week_ahead.title.next") : t("week_ahead.title")}
        </Head>
        {readAgain}
      </div>
      {status && <p className="hint" data-week-ahead-status="">{status}</p>}
      {data.days_off.length > 0 && (
        <p className={styles.sentence} data-week-ahead-days-off="">
          {daysOffWords}
        </p>
      )}
      {data.sentence && !filtered && !leftOut && <p className={styles.sub}>{t("week_ahead.sub")}</p>}
      {data.sentence && !filtered && !leftOut && <p className={styles.sentence} data-week-ahead-sentence="">{plainDates(data.sentence)}</p>}
      {rows.length === 0 ? (
        ((data.state === "empty" && (data.days_off.length === 0 || !!entries)) || ((filtered || leftOut) && every.length > 0)) && (
          <p className={styles.quiet}>{entries ? tn("week_ahead.entries", entries) : t(next ? "week_ahead.empty_next" : "week_ahead.empty")}</p>
        )
      ) : (
        rowList
      )}
      {readWhen}
      <BehindNote coverage={data.coverage} />
    </section>
  );
}
